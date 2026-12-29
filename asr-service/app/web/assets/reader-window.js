const { ref, computed, shallowRef, nextTick, onBeforeUnmount, watch } = Vue

// 只测量已经挂载的行。换行、改字、展开词时间后，以实际高度修正滚动位置。
export function useReaderWindow(rows) {
  const viewport = ref(null)
  const top = ref(0)
  const height = ref(0)
  const sizes = shallowRef(new Map())
  const offsets = computed(() => {
    const result = [0]
    for (const row of rows.value) result.push(result.at(-1) + (sizes.value.get(row.index) || 86))
    return result
  })
  function indexAt(y) {
    let lo = 0, hi = rows.value.length
    while (lo < hi) {
      const mid = (lo + hi) >>> 1
      if (offsets.value[mid + 1] <= y) lo = mid + 1
      else hi = mid
    }
    return lo
  }
  const windowed = computed(() => {
    const start = Math.max(0, indexAt(top.value) - 4)
    const end = Math.min(rows.value.length, indexAt(top.value + height.value) + 5)
    return {
      rows: rows.value.slice(start, end),
      style: { paddingTop: offsets.value[start] + 'px', paddingBottom: offsets.value.at(-1) - offsets.value[end] + 'px' },
    }
  })
  const observer = new ResizeObserver(entries => {
    const next = new Map(sizes.value)
    const first = indexAt(top.value)
    let shift = 0
    for (const { target } of entries) {
      if (target === viewport.value) {
        height.value = target.clientHeight
        continue
      }
      const index = Number(target.dataset.index)
      if (!target.isConnected || !target.offsetHeight) continue
      if (index < first) shift += target.offsetHeight - (next.get(index) || 86)
      next.set(index, target.offsetHeight)
    }
    sizes.value = next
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
    if (!el || index < 0 || index >= rows.value.length) return
    const starts = offsets.value
    if (starts[index] < el.scrollTop || starts[index + 1] > el.scrollTop + el.clientHeight) {
      top.value = Math.max(0, starts[index] - el.clientHeight / 3)
      el.scrollTop = top.value
    }
    // 显式定位时，内层滚动到末段仍可能落在浏览器可视区之外。播放跟随只滚动内层。
    if (scrollPage) {
      await nextTick()
      // 先露出阅读器，避免未测量行的高度修正把命中句挤出外层工作区。
      el.scrollIntoView({ block: 'nearest' })
      const target = el.querySelector('[data-index="' + index + '"] .line-text')
      target?.scrollIntoView({ block: 'nearest' })
      if (focus) target?.focus({ preventScroll: true })
    }
  }
  return { viewport, windowed, top, reveal, measure }
}
