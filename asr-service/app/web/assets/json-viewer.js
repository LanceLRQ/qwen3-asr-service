const { computed, ref, reactive, nextTick, onBeforeUnmount } = Vue
const { tr } = window.AsrCommon

// 每次只枚举展开的对象。词时间和长稿数组仅为当前页创建节点。
const JsonGroup = {
  name: 'JsonGroup',
  props: { value: [Object, Array] },
  setup({ value }) {
    const expanded = reactive(new Set())
    const pageSize = 50
    const start = ref(0)
    const array = Array.isArray(value)
    const names = array ? null : Object.keys(value)
    const count = array ? value.length : names.length
    const end = computed(() => Math.min(start.value + pageSize, count))
    const keys = computed(() => array
      ? Array.from({ length: end.value - start.value }, (_, i) => start.value + i)
      : names.slice(start.value, end.value))
    function size(item) {
      return Array.isArray(item) ? '[' + item.length + ']' : '{' + Object.keys(item).length + '}'
    }
    return { tr, expanded, array, keys, start, end, count, pageSize, size }
  },
  template: `
    <div class="json-branch">
      <div v-if="count > pageSize" class="json-pages">
        <button class="iconbtn" :aria-label="tr('上一页', 'Previous page')" :disabled="!start" @click="start -= pageSize"><a-icon name="back"></a-icon></button>
        <span>{{ start + 1 }}–{{ end }} / {{ count }}</span>
        <button class="iconbtn" :aria-label="tr('下一页', 'Next page')" :disabled="end === count" @click="start += pageSize"><a-icon name="arrow"></a-icon></button>
      </div>
      <template v-for="key in keys" :key="key">
        <details v-if="value[key] !== null && typeof value[key] === 'object'" :open="expanded.has(key)"
          @toggle="$event.target.open ? expanded.add(key) : expanded.delete(key)">
          <summary>{{ array ? '[' + key + ']' : key }} <span>{{ size(value[key]) }}</span></summary>
          <json-group v-if="expanded.has(key)" :value="value[key]"></json-group>
        </details>
        <div v-else class="json-leaf"><span>{{ array ? '[' + key + ']' : key }}: </span>{{ JSON.stringify(value[key]) }}</div>
      </template>
    </div>`,
}

export default {
  components: { JsonGroup },
  props: { value: Object },
  setup(props) {
    const text = computed(() => JSON.stringify(props.value, null, 2))
    const tree = ref(false)
    const viewer = ref(null)
    const selection = ref(null)
    const copyButton = ref(null)
    const status = ref('')
    let timer
    onBeforeUnmount(() => clearTimeout(timer))
    function switchView(next) {
      tree.value = next
      status.value = ''
      viewer.value.scrollIntoView({ block: 'start' })
    }
    async function copy() {
      clearTimeout(timer)
      const clipboard = navigator.clipboard
      let ok = clipboard && await clipboard.writeText(text.value).then(() => true, () => false)
      if (!ok) {
        status.value = 'manual'
        await nextTick()
        if (!selection.value) return
        selection.value.focus({ preventScroll: true })
        selection.value.select()
        // 内网 HTTP 可能没有 Clipboard API。失败时保留选区供手动复制。
        if (!clipboard) ok = document.execCommand?.('copy')
        if (!ok) return selection.value.scrollIntoView({ block: 'center' })
        copyButton.value.focus({ preventScroll: true })
      }
      status.value = 'copied'
      timer = setTimeout(() => { status.value = '' }, 2200)
    }
    return { tr, text, tree, viewer, selection, copyButton, status, switchView, copy }
  },
  template: `
    <div class="json-viewer" ref="viewer">
      <div class="json-toolbar">
        <div class="json-mode" role="group" :aria-label="tr('JSON 视图', 'JSON view')">
          <button :aria-pressed="!tree" @click="switchView(false)">{{ tr('文本', 'Text') }}</button>
          <button :aria-pressed="tree" @click="switchView(true)">{{ tr('树形', 'Tree') }}</button>
        </div>
        <button class="btn quiet copy-json" ref="copyButton" @click="copy" :aria-label="tr('复制原始 JSON', 'Copy raw JSON')">
          <a-icon :name="status === 'copied' ? 'check' : 'copy'"></a-icon>
          <span aria-live="polite">{{ status === 'copied' ? tr('已复制', 'Copied') : tr('复制 JSON', 'Copy JSON') }}</span>
        </button>
      </div>
      <label class="note json-manual" v-if="status === 'manual'">{{ tr('请手动复制选中的 JSON。', 'Copy the selected JSON manually.') }}
        <textarea ref="selection" class="field" rows="4" readonly :value="text" @focus="$event.target.select()"></textarea>
      </label>
      <json-group v-show="tree" :value="value"></json-group>
      <pre v-if="!tree" class="json-pre">{{ text }}</pre>
    </div>`,
}
