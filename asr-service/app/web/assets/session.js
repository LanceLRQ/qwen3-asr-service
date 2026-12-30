// 预检和握手共用一份字段清单。只有显示且可用的选项才进入 start。
export function streamControls(caps, settings, presets) {
  const { features = {}, output_toggles, speaker_labels, speaker_identification } = caps
  const language = caps.language_hint === true
  const scenePreset = caps.scene_preset_tunable === true && presets.length > 0
  const identify = speaker_labels && speaker_identification && settings.diarize !== false
  const toggles = []
  const numbers = []
  const options = { type: 'start', audio_fs: 16000, wav_name: settings.wav_name?.trim() || 'stream' }
  if (language && settings.language.trim() && settings.language.trim() !== 'auto') {
    options.language = settings.language.trim()
  }
  if (scenePreset && presets.includes(settings.scene_preset)) options.scene_preset = settings.scene_preset
  if (caps.chunk_size_tunable) numbers.push(['chunk_size_sec', 'chunkSize', 0.5, 5, 0.1])
  if (caps.noise_filter_tunable) {
    toggles.push(['noise_filter', 'noiseFilter', true])
    if (settings.noise_filter === true) {
      numbers.push(['energy_floor_dbfs', 'energyFloor', -90, 0, 1], ['snr_min_db', 'snrMin', 0, 40, 1])
    }
  }
  if (caps.endpoint_tunable) {
    numbers.push(['max_end_silence_ms', 'endSilence', 200, 2000, 50], ['max_segment_sec', 'segmentSec', 1, 60, 1])
  }
  if (output_toggles) {
    if (speaker_labels) toggles.push(['diarize', 'diarize', features.speaker_labels?.can_disable])
    if (caps.word_timestamps) toggles.push(['with_words', 'words', features.word_timestamps?.can_disable])
    // with_punc 只控制本地补标点，can_disable 描述能否保证移除所有标点。
    if (features.punctuation?.auxiliary === 'punc' || features.punctuation?.can_disable) {
      toggles.push(['with_punc', 'punc', true])
    }
  }
  if (speaker_labels && caps.speaker_tunable && settings.diarize !== false) {
    numbers.push(['speaker_threshold', 'spkThreshold', 0.2, 0.9, 0.05],
      ['speaker_min_seg_ms', 'spkMinSeg', 0, 10000, 100], ['speaker_max', 'spkMax', 1, 50, 1])
    if (identify && settings.identify_speakers) {
      numbers.push(['speaker_id_threshold', 'idThreshold', 0, 1, 0.05], ['speaker_id_margin', 'idMargin', 0, 1, 0.05])
    }
  }
  if (identify && settings.identify_speakers != null) {
    options.identify_speakers = settings.identify_speakers
    if (settings.identify_speakers && settings.return_speaker_id != null) {
      options.return_speaker_id = settings.return_speaker_id
    }
  }
  for (const [key, , canDisable] of toggles) {
    if (settings[key] === true || (canDisable && settings[key] === false)) options[key] = settings[key]
  }
  for (const [key] of numbers) {
    if (settings[key] != null) options[key] = settings[key]
  }
  return { toggles, numbers, language, scenePreset, identify, options }
}

// 自动匹配只属于当前句。仅显式登记回执可回填本场同标签的其他句子。
export function newSession(id) {
  const finalized = new Set()
  const partials = Vue.reactive(new Map())
  const speakers = Vue.reactive(new Map())
  const enrollments = Vue.reactive(new Map())
  function receive(message) {
    const { seg_id, speaker, speaker_name, speaker_id } = message
    if (!Number.isSafeInteger(seg_id) || seg_id < 0 || finalized.has(seg_id)) return
    if (message.type === 'partial') {
      partials.set(seg_id, message.text)
      return
    }
    finalized.add(seg_id)
    partials.delete(seg_id)
    let identity
    if (speaker && !enrollments.has(speaker)) {
      identity = { label: speaker, name: speaker_name, speakerId: speaker_id }
      const previous = speakers.get(speaker)
      if (!previous || previous.name !== speaker_name || previous.speakerId !== speaker_id) {
        speakers.set(speaker, identity)
      }
    }
    return { ...message, key: id + '-' + seg_id, sessionId: id,
      get identity() { return enrollments.get(speaker) || identity } }
  }
  return { id, partials, speakers, enrollments, receive }
}
