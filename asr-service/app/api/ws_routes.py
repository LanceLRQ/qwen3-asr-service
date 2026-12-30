"""实时转写统一端点 WS /v2/asr/stream（后端无关）。

两种 serve-mode 共用此端点；启动时注入"活动后端"（路线 B / 路线 A），
二者实现同一 StreamBackend 接口。连接即下发 session.created 声明协议/后端/能力。
鉴权复用 cfg.API_KEY + hmac.compare_digest（与 HTTP 一致）。
"""
import asyncio
import hmac
import json
import logging
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

import app.config as cfg
from app.engines.asr_result import TranscriptionError
from app.pipeline.sentence_segmenter import has_recognized_punctuation, has_sentence_punctuation
from app.api.ws_schemas import SessionCreated, SessionClosed, ErrorMsg, EnrollMsg, EnrollAck

logger = logging.getLogger(__name__)

ws_router_stream = APIRouter(prefix="/v2/asr")

# 活动后端，由 main.py 启动时注入
_backend = None


def init_ws_stream(backend):
    """注入活动后端（VadOfflineBackend / VllmStreamBackend）。"""
    global _backend
    _backend = backend


async def verify_ws_token(ws: WebSocket) -> bool:
    """WS 鉴权：未配置 API_KEY 时放行；否则校验 query `token` 或 Authorization Bearer。"""
    if not cfg.API_KEY:
        return True
    token = ws.query_params.get("token")
    if token is None:
        auth = ws.headers.get("authorization")
        if auth and auth.lower().startswith("bearer "):
            token = auth[7:]
    return token is not None and hmac.compare_digest(token, cfg.API_KEY)


async def receive_while_consuming(ws, consumer, deadline):
    """消费结束或失败时唤醒接收循环，即使客户端正等待服务端回包。"""
    receive = asyncio.create_task(ws.receive())
    try:
        done, _ = await asyncio.wait(
            (receive, consumer), timeout=deadline - asyncio.get_running_loop().time(),
            return_when=asyncio.FIRST_COMPLETED)
        if consumer in done:
            consumer.result()
            return None
        if not done:
            raise asyncio.TimeoutError
        return receive.result()
    finally:
        if not receive.done():
            receive.cancel()
            await asyncio.gather(receive, return_exceptions=True)


async def release_stream_session(backend, session):
    """关闭远端推理会话后归还准入名额，本地后端只需同步释放。"""
    try:
        close = getattr(session, "aclose", None)
        if close is not None:
            await close()
    finally:
        backend.release(session)


@ws_router_stream.websocket("/stream")
async def stream(ws: WebSocket):
    # 鉴权（在 accept 前，失败以 1008 关闭）
    if not await verify_ws_token(ws):
        await ws.close(code=1008)
        return
    if _backend is None:
        await ws.close(code=1011)      # 服务未就绪（未注入后端）
        return
    # 并发准入（超额 1013）
    if not await _backend.acquire():
        await ws.close(code=1013)
        return

    # acquire 成功后任何失败路径（含 accept 异常）都必须经 finally 释放计数
    session = None
    consume_task = None
    recv_bytes = 0
    sent_msgs = 0
    backlog_bytes = 0      # 已入队未处理完的字节数（接收侧增、消费侧减，单循环内无竞态）
    try:
        await ws.accept()
        # 连接即声明协议/后端/能力/服务端限制（客户端据 limits 自适应控速）
        await ws.send_json(SessionCreated(
            mode=_backend.mode,
            backend=_backend.backend,
            capabilities=_backend.capabilities,
            limits={
                "max_frame_bytes": cfg.STREAM_MAX_FRAME_BYTES,
                "max_backlog_bytes": cfg.STREAM_MAX_BACKLOG_BYTES,
            },
        ).model_dump())

        sid = uuid4().hex
        session = _backend.create_session(sid)
        logger.info(f"[stream] WS accepted sid={sid[:8]}")

        # 会话级超时：从 accept 起计 STREAM_MAX_SESSION_SECONDS（含等待 start 阶段）
        loop = asyncio.get_running_loop()
        deadline = loop.time() + cfg.STREAM_MAX_SESSION_SECONDS

        start_msg = await asyncio.wait_for(             # 首条 {type:"start", ...}
            ws.receive_json(), timeout=deadline - loop.time())
        logger.info(f"[stream] 收到 start: {start_msg}")
        try:
            # VAD 边界是 OpenAI 兼容层内部事件，原生客户端不能开启。
            start_msg.pop("emit_vad_events", None)
            for key in ("identify_speakers", "return_speaker_id"):
                if not isinstance(start_msg.get(key, False), bool):
                    raise ValueError(f"{key} 必须为布尔值")
            warnings = session.configure(start_msg) or []
        except ValueError as e:
            # 配置校验失败属客户端错误，消息为服务端自产文案，可直接回传
            await ws.send_json(ErrorMsg(
                code="invalid_config", message=str(e), fatal=True).model_dump())
            return
        # 参数合法但对应功能未启用：非致命软提示（fatal=False 不断连），改进既往静默忽略
        if warnings:
            await ws.send_json(ErrorMsg(
                code="params_ignored",
                message="以下参数无法生效: " + ", ".join(warnings),
                fatal=False).model_dump())

        # ── 收发解耦：接收循环只入队，独立任务消费（VAD/ASR/发送）──
        # 推理慢于实时时积压留在应用层队列，接收不阻塞，pong 可被及时读取，
        # 避免 websockets 接收队列满 → 读帧暂停 → keepalive 误判超时杀连接。
        frame_q: asyncio.Queue = asyncio.Queue()

        async def _send_event(event):
            nonlocal sent_msgs
            failed = event.pop("warnings", [])
            if (event["type"] == "final" and event["text"].strip()
                    and "with_punc" not in warnings):
                # 远端可能只能从本次返回判断是否自带标点。增量后端也以 final 为准。
                if start_msg.get("with_punc") is True and not has_sentence_punctuation(event["text"]):
                    failed.append("with_punc")
                elif start_msg.get("with_punc") is False and has_recognized_punctuation(event["text"]):
                    await ws.send_json(ErrorMsg(code="params_ignored", seg_id=event["seg_id"],
                                                message="原生标点无法关闭: with_punc").model_dump())
                    sent_msgs += 1
            if failed:
                await ws.send_json(ErrorMsg(
                    code="auxiliary_failed", seg_id=event["seg_id"],
                    message="辅助处理未完成: " + ", ".join(dict.fromkeys(failed))).model_dump())
                sent_msgs += 1
            await ws.send_json(event)
            sent_msgs += 1

        async def _consume():
            nonlocal backlog_bytes, sent_msgs
            while True:
                item = await frame_q.get()
                if item is None:                    # stop 哨兵：冲刷末句后结束
                    async for r in session.flush():
                        await _send_event(r)
                    return
                if isinstance(item, tuple):
                    # 控制消息走消费协程（与 final 同一发送方，避免并发写 WS）
                    if item[0] == "enroll_error":      # 接收侧校验失败的回执（单发送方约束）
                        await ws.send_json(ErrorMsg(
                            code="enroll_failed", message=item[1]).model_dump())
                        sent_msgs += 1
                        continue
                    try:
                        ack = await session.handle_enroll(item[1])
                        await ws.send_json(EnrollAck(**ack).model_dump())
                    except ValueError as e:
                        await ws.send_json(ErrorMsg(
                            code="enroll_failed", message=str(e)).model_dump())
                    except Exception as e:
                        logger.warning(f"声纹登记失败: {e}", exc_info=True)
                        await ws.send_json(ErrorMsg(
                            code="enroll_failed", message="声纹登记失败").model_dump())
                    sent_msgs += 1
                    continue
                try:
                    async for r in session.feed_audio(item):
                        await _send_event(r)
                except (WebSocketDisconnect, TranscriptionError):
                    raise                           # 连接已断，交由主循环统一收尾
                except Exception as e:
                    logger.warning(f"音频处理失败: {e}", exc_info=True)
                    try:
                        await ws.send_json(ErrorMsg(
                            code="feed_failed", message="音频处理失败").model_dump())
                    except Exception:
                        return                      # 连接不可用，结束消费
                finally:
                    backlog_bytes -= len(item)

        consume_task = asyncio.create_task(_consume())

        while True:
            m = await receive_while_consuming(ws, consume_task, deadline)
            if m is None:
                break
            if m["type"] == "websocket.disconnect":
                logger.info(f"[stream] 客户端断开 sid={sid[:8]} "
                            f"累计收字节={recv_bytes} 累计发消息={sent_msgs}")
                break
            if m.get("bytes") is not None:
                if len(m["bytes"]) > cfg.STREAM_MAX_FRAME_BYTES:
                    logger.warning(f"[stream] 拒收超限帧 sid={sid[:8]} "
                                   f"{len(m['bytes'])}B > {cfg.STREAM_MAX_FRAME_BYTES}B")
                    await ws.send_json(ErrorMsg(
                        code="frame_too_large",
                        message=f"单帧超过上限 {cfg.STREAM_MAX_FRAME_BYTES} 字节").model_dump())
                    continue
                if backlog_bytes + len(m["bytes"]) > cfg.STREAM_MAX_BACKLOG_BYTES:
                    logger.warning(f"[stream] 处理积压超限断开 sid={sid[:8]} "
                                   f"backlog={backlog_bytes}B > {cfg.STREAM_MAX_BACKLOG_BYTES}B")
                    await ws.send_json(ErrorMsg(
                        code="backlog_overflow",
                        message="服务端处理积压超限，请降低推流速率或稍后重试",
                        fatal=True).model_dump())
                    break
                recv_bytes += len(m["bytes"])
                backlog_bytes += len(m["bytes"])
                frame_q.put_nowait(m["bytes"])
            elif m.get("text"):
                if len(m["text"]) > cfg.STREAM_MAX_TEXT_BYTES:   # 控制帧应为小 JSON，超限丢弃防滥用
                    logger.warning(f"[stream] 丢弃超限控制帧 sid={sid[:8]} "
                                   f"{len(m['text'])}B > {cfg.STREAM_MAX_TEXT_BYTES}B")
                    continue
                try:
                    typ = json.loads(m["text"]).get("type")
                except (ValueError, TypeError):
                    typ = None
                if typ == "stop":
                    logger.info(f"[stream] 收到 stop sid={sid[:8]} 累计收字节={recv_bytes}")
                    frame_q.put_nowait(None)
                    await asyncio.wait_for(consume_task, timeout=deadline - loop.time())
                    break
                if typ == "enroll":
                    # 接收侧按 schema 校验（类型/限长），失败入队回执；保持单一发送方
                    try:
                        payload = EnrollMsg(**json.loads(m["text"])).model_dump()
                    except Exception:
                        frame_q.put_nowait(("enroll_error", "enroll 消息格式不合法"))
                    else:
                        frame_q.put_nowait(("enroll", payload))
    except WebSocketDisconnect:
        pass
    except asyncio.TimeoutError:
        logger.info(f"[stream] 会话超时关闭 (>{cfg.STREAM_MAX_SESSION_SECONDS}s) "
                    f"累计收字节={recv_bytes}")
        try:
            await ws.send_json(ErrorMsg(
                code="session_timeout", message="会话超时", fatal=True).model_dump())
        except Exception:
            pass
    except Exception as e:
        logger.error(f"实时会话异常: {e}", exc_info=True)
        try:
            await ws.send_json(ErrorMsg(code="internal", message="内部错误", fatal=True).model_dump())
        except Exception:
            pass
    finally:
        # 先停消费任务再发收尾消息，避免两个协程并发写同一 WS
        if consume_task is not None and not consume_task.done():
            consume_task.cancel()
            try:
                await consume_task
            except (asyncio.CancelledError, Exception):
                pass
        await release_stream_session(_backend, session)
        try:
            await ws.send_json(SessionClosed(reason="end").model_dump())
            await ws.close(code=1000)
        except Exception:
            pass
