const { ref, computed, shallowRef, triggerRef, nextTick, onBeforeUnmount, watch } = Vue

// 只测量已经挂载的行。换行、改字、展开词时间后，以实际高度修正滚动位置。
export function useReaderWindow(slots) {
  const viewport = ref(null)
  const top = ref(0)
  const height = ref(0)
  // 显示行包含独立事件，与原稿段号分开计数。用树状数组累计实测高度与预估值的差，单行换行不用重建整张偏移表。
  const estimate = 64
  const delta = shallowRef()
  let count, sizes
  // 排序、筛选会改变槽位，旧行高不能沿用到另一句。
  watch(slots, next => {
    count = next.length
    sizes = new Uint32Array(count)
    delta.value = new Float64Array(count + 1)
    top.value = 0
    if (viewport.value) viewport.value.scrollTop = 0
  }, { immediate: true, flush: 'sync' })
  function offset(index) {
    const tree = delta.value
    let y = index * estimate
    for (let i = index; i > 0; i -= i & -i) y += tree[i]
    return y
  }
  function indexAt(y) {
    let lo = 0, hi = count
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      if (offset(mid + 1) <= y) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  const windowed = computed(() => {
    const start = Math.max(0, indexAt(top.value) - 4)
    const end = Math.min(count, indexAt(top.value + height.value) + 5)
    return {
      start, rows: slots.value.slice(start, end),
      style: { paddingTop: offset(start) + 'px', paddingBottom: offset(count) - offset(end) + 'px' },
    }
  })
  const observer = new ResizeObserver(entries => {
    const first = indexAt(top.value)
    let shift = 0, changed = false
    for (const { target } of entries) {
      if (target === viewport.value) {
        height.value = target.clientHeight
        continue
      }
      const index = Number(target.dataset.slot)
      const measured = target.offsetHeight
      if (!target.isConnected || !measured || measured === sizes[index]) continue
      const diff = measured - (sizes[index] || estimate)
      sizes[index] = measured
      if (!diff) continue
      if (index < first) shift += diff
      for (let i = index + 1; i <= count; i += i & -i) delta.value[i] += diff
      changed = true
    }
    if (changed) triggerRef(delta)
    if (shift && viewport.value) {
      top.value += shift
      nextTick(() => { if (viewport.value) viewport.value.scrollTop = top.value })
    }
  })
  const mounted = new Map()
  function measure(element, index) {
    const previous = mounted.get(index)
    if (previous === element) return
    if (previous) observer.unobserve(previous)
    if (element) {
      mounted.set(index, element)
      observer.observe(element)
    } else mounted.delete(index)
  }
  watch(viewport, (element, previous) => {
    if (previous) observer.unobserve(previous)
    if (element) {
      observer.observe(element)
      height.value = element.clientHeight
    }
  })
  onBeforeUnmount(() => observer.disconnect())
  async function reveal(index, focus = false, scrollPage = false) {
    const el = viewport.value
    if (!el || index < 0 || index >= count) return
    const start = offset(index)
    if (start < el.scrollTop || offset(index + 1) > el.scrollTop + el.clientHeight) {
      top.value = Math.max(0, start - el.clientHeight / 3)
      el.scrollTop = top.value
    }
    // 显式定位时，内层滚动到末段仍可能落在浏览器可视区之外。播放跟随只滚动内层。
    if (scrollPage) {
      await nextTick()
      const target = el.querySelector('[data-slot="' + index + '"] .line-text')
      target?.scrollIntoView({ block: 'nearest' })
      if (focus) target?.focus({ preventScroll: true })
    }
  }
  return { viewport, windowed, top, reveal, measure }
}
