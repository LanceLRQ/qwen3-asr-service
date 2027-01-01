// UI 不按设备名猜测能力。服务声明、握手和实际结果分别负责不同阶段。
export function fileFeatures(caps) {
  const punc = caps?.features?.punctuation
  const available = feature => !!(feature?.native || feature?.auxiliary)
  return {
    context: available(caps?.features?.context),
    hotwords: available(caps?.features?.hotwords),
    itn: available(caps?.features?.itn),
    punc: punc?.auxiliary === 'punc',
    canStrip: !!punc?.can_disable,
    nativePunc: punc?.native,
    omitWords: caps?.features?.word_timestamps?.can_disable !== false,
    omitSpeaker: caps?.features?.speaker_labels?.can_disable !== false,
    align: !!caps?.word_timestamps,
    speaker: !!caps?.speaker_labels,
    speakerDb: !!caps?.speaker_identification && !!caps.speaker_labels,
    tagging: !!caps?.audio_tagging,
    scene: !!caps?.scene,
    defaults: caps?.defaults || {},
  }
}

export const isChinese = language => /^(?:zh(?:[-_].+)?|chinese)$/i.test(language?.trim())

// 一个请求只生成一次选项快照。未指定的值不发送，保留 false 与数值 0。
export function fileOptions(caps, settings) {
  const srv = fileFeatures(caps)
  const { adv, identifySpeakers, returnSpeakerId, scenePreset, tagOnly, tagScene, language } = settings
  const options = {}
  if (scenePreset && (tagOnly ? tagScene : srv.scene) && caps?.scene_presets?.includes(scenePreset)) {
    options.scene_preset = scenePreset
  }
  if (tagOnly) return { ...options, with_scene: !!tagScene }
  if (language?.trim()) options.language = language.trim()
  if (srv.context && settings.context?.trim()) options.context = settings.context.trim()
  if (srv.hotwords && settings.hotwords?.trim()) {
    options.hotwords = [...new Set(settings.hotwords.split('\n').map(word => word.trim()).filter(Boolean))]
  }
  if (srv.itn && settings.withItn && isChinese(language)) options.with_itn = true
  if (adv.maxSegment != null) options.max_segment = adv.maxSegment
  if (srv.align && adv.withWords != null && (adv.withWords || srv.omitWords)) options.with_words = adv.withWords
  if (srv.punc && adv.withPunc != null) options.with_punc = adv.withPunc
  if (srv.speaker && adv.diarize != null && (adv.diarize || srv.omitSpeaker)) options.diarize = adv.diarize
  if (srv.speakerDb && identifySpeakers && adv.diarize !== false) {
    options.identify_speakers = true
    if (returnSpeakerId) options.return_speaker_id = true
    if (adv.idThreshold != null) options.speaker_id_threshold = adv.idThreshold
    if (adv.idMargin != null) options.speaker_id_margin = adv.idMargin
  }
  return options
}
