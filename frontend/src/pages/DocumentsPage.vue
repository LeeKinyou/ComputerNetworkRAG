<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  BookMarked,
  Check,
  ChevronRight,
  CornerDownRight,
  FileCode2,
  FileText,
  FileType2,
  Layers,
  Loader2,
  Pencil,
  Presentation,
  Quote,
  RefreshCw,
  Search,
  Upload,
  Waypoints,
  X,
} from 'lucide-vue-next'
import { ApiError, api, type DocumentCitations, type DocumentGraphResult, type DocumentSummary } from '@/api/client'
import { useAuth } from '@/composables/useAuth'

const COURSE_ID = 'course_cn'
const route = useRoute()
const { isTeacher } = useAuth()

interface DocRow {
  id: string
  title: string
  type: string
  size: string
  status: string
  chunkCount: number
  graphNodes: number
  graphTopic: string
  graphStatus: string
  graphError: string
  chapterId: string
  chapter: string
  updated: string
  citations: number
  quality: { label: string; tone: string }
}

const typeIcon: Record<string, typeof FileText> = {
  pdf: FileText,
  md: FileCode2,
  docx: FileType2,
  pptx: Presentation,
  txt: FileText,
}

const statusText: Record<string, string> = {
  ready: '已就绪',
  parsing: '解析中',
  failed: '失败',
}

const statusTone: Record<string, string> = {
  ready: 'bg-success',
  parsing: 'bg-brand animate-soft-pulse',
  failed: 'bg-[#E36A6A]',
}

const docList = ref<DocRow[]>([])
const chapters = ref<{ id: string; title: string }[]>([])
const searchKeyword = ref('')
const filterChapterId = ref('')
const isDragging = ref(false)
const previewPanelRef = ref<HTMLElement | null>(null)
const uploadChapterId = ref('')
const savingChapter = ref(false)
const selectedId = ref('')
const chunkList = ref<{ id: string; ordinal: number; text: string; topic: string; score: number }[]>([])
const chunkTotal = ref(0)
const chunkOffset = ref(0)
const loadingMoreChunks = ref(false)
const expandedChunks = ref<Record<string, boolean>>({})
const citationInfo = ref<DocumentCitations | null>(null)
const citationsLoading = ref(false)
// 从问答页「引用原文 → 定位」跳过来时，高亮这一段切片
const highlightChunk = ref('')
const highlightMatched = computed(() =>
  Boolean(highlightChunk.value && chunkList.value.some((c) => c.id === highlightChunk.value)),
)
const uploading = ref(false)
const extractingGraph = ref(false)
const deleting = ref(false)
const confirmDeleteDocId = ref('')
const renamingDocId = ref('')
const renameDraft = ref('')
const savingRename = ref(false)
const loading = ref(true)
const notice = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
let pollTimer: number | undefined

const filteredDocs = computed(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  return docList.value.filter((doc) => {
    if (filterChapterId.value === '__none__' && doc.chapterId) return false
    if (filterChapterId.value && filterChapterId.value !== '__none__' && doc.chapterId !== filterChapterId.value) {
      return false
    }
    if (!kw) return true
    return (
      doc.title.toLowerCase().includes(kw) ||
      doc.chapter.toLowerCase().includes(kw) ||
      doc.type.toLowerCase().includes(kw)
    )
  })
})

const EMPTY_DOC: DocRow = {
  id: '',
  title: '还没有课程文档',
  type: 'txt',
  size: '—',
  status: 'ready',
  chunkCount: 0,
  graphNodes: 0,
  graphTopic: '',
  graphStatus: 'idle',
  graphError: '',
  chapterId: '',
  chapter: '—',
  updated: '—',
  citations: 0,
  quality: { label: '—', tone: 'text-muted' },
}

const selected = computed(
  () => docList.value.find((item) => item.id === selectedId.value) ?? docList.value[0] ?? EMPTY_DOC,
)

function extOf(filename: string, mime: string): string {
  const name = filename.toLowerCase()
  for (const key of ['pdf', 'docx', 'pptx', 'md', 'txt']) {
    if (name.endsWith(`.${key}`)) return key
  }
  if (mime.includes('pdf')) return 'pdf'
  if (mime.includes('word')) return 'docx'
  if (mime.includes('presentation')) return 'pptx'
  if (mime.includes('markdown')) return 'md'
  return 'txt'
}

function formatSize(bytes: number): string {
  if (!bytes) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function formatDay(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`
}

function mapDoc(item: DocumentSummary): DocRow {
  const chapter = chapters.value.find((entry) => entry.id === item.chapter_id)
  return {
    id: item.id,
    title: item.title || item.filename,
    type: extOf(item.filename, item.mime),
    size: formatSize(item.size),
    status: item.status === 'failed' ? 'failed' : item.status === 'parsing' ? 'parsing' : 'ready',
    chunkCount: item.chunk_count,
    graphNodes: item.graph_node_count ?? 0,
    graphTopic: item.graph_topic ?? '',
    graphStatus: item.graph_status ?? 'idle',
    graphError: item.graph_error ?? '',
    chapterId: item.chapter_id ?? '',
    chapter: chapter?.title ?? '未挂章节',
    updated: formatDay(item.created_at),
    citations: item.citation_count ?? 0,
    quality:
      item.status === 'failed'
        ? { label: '需修复', tone: 'text-[#E36A6A]' }
        : item.chunk_count
          ? { label: '好', tone: 'text-success' }
          : { label: '待解析', tone: 'text-muted' },
  }
}

function syncPolling() {
  const hasExtracting = docList.value.some((doc) => doc.graphStatus === 'extracting')
  if (hasExtracting && !pollTimer) {
    pollTimer = window.setInterval(() => {
      void loadDocs(true)
    }, 2500)
  } else if (!hasExtracting && pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
}

async function loadDocs(silent = false) {
  if (!silent) loading.value = true
  try {
    const [documents, chapterList] = await Promise.all([
      api.get<{ items: DocumentSummary[] }>(`/courses/${COURSE_ID}/documents`),
      api.get<{ items: { id: string; title: string }[] }>(`/courses/${COURSE_ID}/chapters`),
    ])
    chapters.value = chapterList.items
    docList.value = documents.items.map(mapDoc)
    if (!silent) {
      highlightChunk.value = typeof route.query.chunk === 'string' ? route.query.chunk : ''
      const queryDoc = typeof route.query.doc === 'string' ? route.query.doc : ''
      if (queryDoc && docList.value.some((item) => item.id === queryDoc)) {
        selectedId.value = queryDoc
      } else if (!selectedId.value || !docList.value.some((item) => item.id === selectedId.value)) {
        selectedId.value = docList.value[0]?.id ?? ''
      }
      notice.value = ''
    } else if (!selectedId.value || !docList.value.some((item) => item.id === selectedId.value)) {
      selectedId.value = docList.value[0]?.id ?? ''
    }
    syncPolling()
  } catch (error) {
    if (!silent) notice.value = error instanceof ApiError ? error.message : '知识库加载失败'
  } finally {
    if (!silent) loading.value = false
  }
}

function selectDoc(docId: string) {
  if (docId !== selectedId.value) {
    highlightChunk.value = ''
    expandedChunks.value = {}
  }
  selectedId.value = docId
  if (typeof window !== 'undefined' && window.innerWidth < 1280) {
    window.setTimeout(() => {
      previewPanelRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 60)
  }
}

function toggleChunkExpand(chunkId: string) {
  expandedChunks.value = {
    ...expandedChunks.value,
    [chunkId]: !expandedChunks.value[chunkId],
  }
}

async function loadChunks(append = false) {
  if (!selectedId.value) {
    chunkList.value = []
    chunkTotal.value = 0
    chunkOffset.value = 0
    return
  }
  if (append) loadingMoreChunks.value = true
  try {
    const params = new URLSearchParams({ limit: '50' })
    if (append) {
      params.set('offset', String(chunkOffset.value))
    } else if (highlightChunk.value) {
      params.set('around_chunk_id', highlightChunk.value)
    }
    const result = await api.get<{
      total?: number
      offset?: number
      items: { chunk_id: string; ordinal?: number; section_path: string[]; page: number | null; text: string }[]
    }>(`/documents/${selectedId.value}/chunks?${params.toString()}`)
    const mapped = (result.items ?? []).map((chunk, idx) => ({
      id: chunk.chunk_id,
      ordinal: chunk.ordinal ?? (result.offset ?? 0) + idx,
      text: chunk.text,
      topic: chunk.section_path?.length
        ? chunk.section_path[chunk.section_path.length - 1]
        : chunk.page
          ? `第 ${chunk.page} 页`
          : '课程材料',
      score: 1,
    }))
    chunkList.value = append ? [...chunkList.value, ...mapped] : mapped
    chunkTotal.value = result.total ?? chunkList.value.length
    chunkOffset.value = (result.offset ?? 0) + mapped.length
    if (highlightChunk.value && mapped.some((c) => c.id === highlightChunk.value)) {
      expandedChunks.value = { ...expandedChunks.value, [highlightChunk.value]: true }
    }
  } catch {
    if (!append) chunkList.value = []
  } finally {
    loadingMoreChunks.value = false
    if (!append) void nextTick(focusChunk)
  }
}

function focusChunk() {
  if (!highlightChunk.value) return
  const target = document.querySelector(`[data-chunk="${highlightChunk.value}"]`)
  if (target) target.scrollIntoView({ block: 'center', behavior: 'smooth' })
}

async function loadCitations() {
  if (!selectedId.value) {
    citationInfo.value = null
    return
  }
  citationsLoading.value = true
  try {
    citationInfo.value = await api.get<DocumentCitations>(
      `/documents/${selectedId.value}/citations?limit=3`,
    )
  } catch {
    citationInfo.value = null
  } finally {
    citationsLoading.value = false
  }
}

const citedChunks = computed(() => citationInfo.value?.chunk_counts ?? {})

function pickFile() {
  fileInput.value?.click()
}

function graphNotice(prefix: string, graph?: DocumentGraphResult): string {
  if (!graph) return `${prefix} 已入库`
  if (graph.status === 'extracting') {
    return `${prefix} 已入库并可检索，正在后台抽取知识图谱…`
  }
  if (graph.status === 'ready') {
    return `${prefix} 已入库，图谱新增 ${graph.nodes} 个节点、${graph.relations} 条关系`
  }
  const reason = graph.message ?? (graph.status === 'empty' ? '文档中没有可用节点' : '可稍后重试')
  return `${prefix} 已入库；图谱未生成（${reason}）`
}

const MAX_DOC_BYTES = 20 * 1024 * 1024
const ALLOWED_EXTS = new Set(['md', 'markdown', 'txt', 'pdf', 'docx', 'pptx'])

async function uploadSelectedFile(file: File) {
  if (uploading.value) return
  const ext = file.name.includes('.') ? file.name.split('.').pop()?.toLowerCase() ?? '' : ''
  if (!ALLOWED_EXTS.has(ext)) {
    notice.value = `暂不支持 .${ext || '未知'} 格式，请上传 md / txt / pdf / docx / pptx 文件。`
    return
  }
  if (file.size > MAX_DOC_BYTES) {
    notice.value = `文件「${file.name}」大小 ${(file.size / 1024 / 1024).toFixed(1)} MB，超过了 20 MB 上限。`
    return
  }
  uploading.value = true
  notice.value = ''
  try {
    const form = new FormData()
    form.append('file', file)
    form.append('title', file.name.replace(/\.[^.]+$/, ''))
    form.append('async_graph', 'true')
    if (uploadChapterId.value) form.append('chapter_id', uploadChapterId.value)
    const result = await api.upload<{
      id: string
      graph?: DocumentGraphResult
      duplicate_warning?: string | null
    }>(`/courses/${COURSE_ID}/documents`, form)
    await loadDocs()
    if (result?.id) selectedId.value = result.id
    const baseMsg = graphNotice(file.name, result?.graph)
    notice.value = result?.duplicate_warning ? `${baseMsg}（提示：${result.duplicate_warning}）` : baseMsg
  } catch (error) {
    notice.value =
      error instanceof ApiError
        ? {
            UNSUPPORTED_FILE_TYPE: '这个格式暂不支持',
            FILE_TOO_LARGE: '文件超过了 20 MB',
            DOCUMENT_TEXT_UNAVAILABLE: '没有读到可用的文字',
            DOCUMENT_PARSE_FAILED: '文件解析失败，请确认未损坏',
          }[error.code] ?? error.message
        : '上传失败'
  } finally {
    uploading.value = false
  }
}

async function onFile(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  if (!file) return
  await uploadSelectedFile(file)
  target.value = ''
}

function onDragOver(event: DragEvent) {
  if (!isTeacher.value) return
  event.preventDefault()
  isDragging.value = true
}

function onDragLeave() {
  isDragging.value = false
}

async function onDropFile(event: DragEvent) {
  if (!isTeacher.value) return
  event.preventDefault()
  isDragging.value = false
  const file = event.dataTransfer?.files?.[0]
  if (file) await uploadSelectedFile(file)
}

async function updateChapter(event: Event) {
  const doc = selected.value
  if (!doc.id || !isTeacher.value || savingChapter.value) return
  const nextChapterId = (event.target as HTMLSelectElement).value
  savingChapter.value = true
  try {
    await api.patch(`/documents/${doc.id}`, { chapter_id: nextChapterId })
    await loadDocs(true)
    notice.value = `已更新《${doc.title}》的所属章节`
  } catch (error) {
    notice.value = error instanceof ApiError ? error.message : '更新章节失败'
  } finally {
    savingChapter.value = false
  }
}

async function reextractGraph() {
  const doc = selected.value
  if (!doc.id || doc.id.startsWith('doc_seed')) return
  extractingGraph.value = true
  notice.value = ''
  try {
    const result = await api.post<DocumentGraphResult>(
      `/documents/${doc.id}/graph?async_graph=true`,
      {},
    )
    await loadDocs(true)
    notice.value = graphNotice(`《${doc.title}》`, result)
  } catch (error) {
    notice.value = error instanceof ApiError ? error.message : '图谱抽取失败'
  } finally {
    extractingGraph.value = false
  }
}

const totalChunks = computed(() => docList.value.reduce((sum, doc) => sum + doc.chunkCount, 0))
const chapterCount = computed(
  () => new Set(docList.value.map((doc) => doc.chapter).filter((item) => item !== '未挂章节')).size,
)

function startRename() {
  const doc = selected.value
  if (!doc.id || doc.id.startsWith('doc_seed') || !isTeacher.value) return
  renamingDocId.value = doc.id
  renameDraft.value = doc.title
}

async function saveRename() {
  const doc = selected.value
  const nextTitle = renameDraft.value.trim()
  if (!doc.id || !nextTitle || savingRename.value) return
  savingRename.value = true
  try {
    await api.patch(`/documents/${doc.id}`, { title: nextTitle })
    renamingDocId.value = ''
    await loadDocs(true)
    notice.value = `已重命名为《${nextTitle}》`
  } catch (error) {
    notice.value = error instanceof ApiError ? error.message : '重命名失败'
  } finally {
    savingRename.value = false
  }
}

async function removeSelected() {
  const doc = selected.value
  if (!doc.id || doc.id.startsWith('doc_seed')) return
  if (confirmDeleteDocId.value !== doc.id) {
    confirmDeleteDocId.value = doc.id
    return
  }
  confirmDeleteDocId.value = ''
  deleting.value = true
  notice.value = ''
  try {
    await api.del(`/documents/${doc.id}`)
    await loadDocs()
    await loadChunks()
    await loadCitations()
    notice.value = `${doc.title} 已移出知识库`
  } catch (error) {
    notice.value = error instanceof ApiError ? error.message : '删除失败'
  } finally {
    deleting.value = false
  }
}

watch(selectedId, () => {
  confirmDeleteDocId.value = ''
  renamingDocId.value = ''
  void loadChunks()
  void loadCitations()
})

onMounted(() => {
  void loadDocs()
})

onUnmounted(() => {
  if (pollTimer) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
})
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 class="text-[26px] font-semibold leading-tight tracking-[-0.025em]">知识库</h1>
      </div>
      <div v-if="isTeacher" class="flex flex-wrap items-center gap-2">
        <select
          v-model="uploadChapterId"
          aria-label="上传目标章节"
          class="h-9 rounded-full border border-line bg-surface px-3 text-[11px] text-subink outline-none transition-colors hover:border-line-strong"
        >
          <option value="">上传章节：不挂章节</option>
          <option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">
            挂到：{{ chapter.title }}
          </option>
        </select>
        <button
          class="pill-btn h-9 bg-ink pl-3.5 text-canvas hover:opacity-90 disabled:opacity-50"
          :disabled="uploading"
          @click="pickFile"
        >
          <Upload :size="15" />
          {{ uploading ? '正在入库…' : '上传文档' }}
        </button>
      </div>
      <span
        v-else
        class="rounded-full border border-line bg-surface px-3 py-1.5 text-[11px] text-muted"
      >
        只读 · 课程资料由教师维护
      </span>
      <input v-if="isTeacher" ref="fileInput" type="file" class="hidden" accept=".md,.txt,.pdf,.docx,.pptx" @change="onFile" />
    </div>

    <section class="surface mt-5 grid grid-cols-2 divide-line md:grid-cols-4 md:divide-x">
      <div class="px-4 py-3 sm:px-5 sm:py-3.5">
        <div class="text-[10px] text-muted">文档</div>
        <div class="mt-1 text-[19px] font-semibold leading-none">{{ docList.length }}</div>
      </div>
      <div class="px-4 py-3 sm:px-5 sm:py-3.5">
        <div class="text-[10px] text-muted">分块</div>
        <div class="mt-1 text-[19px] font-semibold leading-none">{{ totalChunks }}</div>
      </div>
      <div class="px-4 py-3 sm:px-5 sm:py-3.5">
        <div class="text-[10px] text-muted">覆盖章节</div>
        <div class="mt-1 text-[19px] font-semibold leading-none">{{ chapterCount }}</div>
      </div>
      <div class="flex items-center justify-between px-4 py-3 sm:px-5 sm:py-3.5">
        <div>
          <div class="text-[10px] text-muted">索引</div>
          <div class="mt-1 flex items-center gap-1.5">
            <span class="h-1.5 w-1.5 rounded-full bg-success" />
            <span class="text-[12px] font-medium">实时索引</span>
          </div>
        </div>
        <button class="icon-btn" aria-label="刷新知识库" @click="loadDocs()">
          <RefreshCw :size="14" />
        </button>
      </div>
    </section>

    <p v-if="notice" class="mt-3 rounded-xl border border-line bg-tint-soft px-3.5 py-2 text-[11px] text-subink">
      {{ notice }}
    </p>

    <div class="mt-4 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
      <div class="flex flex-col gap-4">
        <div
          v-if="isTeacher"
          class="flex h-[118px] cursor-pointer flex-col items-center justify-center gap-1.5 rounded-[18px] border border-dashed text-center transition-all duration-200"
          :class="
            isDragging
              ? 'border-brand bg-brand-soft/45'
              : 'border-line-strong bg-surface/55 hover:border-brand/35 hover:bg-brand-soft/25'
          "
          @click="pickFile"
          @dragover="onDragOver"
          @dragleave="onDragLeave"
          @drop="onDropFile"
        >
          <Upload :size="18" :class="isDragging ? 'text-brand' : 'text-muted'" />
          <p class="text-[12px] text-subink">
            {{ isDragging ? '松开鼠标即可上传入库' : '点击或拖拽课程文件到这里上传' }}
          </p>
          <p class="text-[10px] text-muted">支持 md / txt / docx / pdf / pptx（含表格解析）· 单个不超过 20 MB</p>
        </div>

        <section class="surface overflow-hidden">
          <header class="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <h2 class="text-[12.5px] font-medium">全部文档</h2>
              <span class="rounded-md bg-tint px-1.5 py-0.5 text-[10px] text-muted">
                {{ filteredDocs.length }} / {{ docList.length }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-2">
              <select
                v-model="filterChapterId"
                aria-label="按章节筛选文档"
                class="h-7 rounded-full border border-line bg-surface px-2.5 text-[10.5px] text-subink outline-none focus:border-brand/50"
              >
                <option value="">全部章节</option>
                <option value="__none__">未挂章节</option>
                <option v-for="ch in chapters" :key="ch.id" :value="ch.id">{{ ch.title }}</option>
              </select>
              <div class="relative">
                <Search :size="12" class="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
                <input
                  v-model="searchKeyword"
                  type="text"
                  placeholder="搜文档标题"
                  class="h-7 w-[140px] rounded-full border border-line bg-surface pl-7 pr-6 text-[10.5px] text-ink outline-none placeholder:text-muted focus:border-brand/50 sm:w-[170px]"
                />
                <button
                  v-if="searchKeyword"
                  type="button"
                  aria-label="清空搜索"
                  class="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
                  @click="searchKeyword = ''"
                >
                  <X :size="11" />
                </button>
              </div>
              <span class="hidden text-[10px] text-muted sm:inline">{{ loading ? '加载中…' : '按上传时间排序' }}</span>
            </div>
          </header>

          <div
            class="hidden grid-cols-[1fr_76px_44px_44px_48px_62px_78px_16px] gap-3 border-b border-line px-4 py-2 text-[9.5px] text-muted sm:px-5 md:grid"
          >
            <span>文档</span>
            <span>章节</span>
            <span>分块</span>
            <span>引用</span>
            <span>质量</span>
            <span>状态</span>
            <span>上传</span>
            <span />
          </div>

          <ul>
            <li
              v-for="doc in filteredDocs"
              :key="doc.id"
              class="grid cursor-pointer grid-cols-1 items-center gap-2 border-b border-line px-4 py-3 transition-colors last:border-b-0 sm:px-5 md:grid-cols-[1fr_76px_44px_44px_48px_62px_78px_16px] md:gap-3"
              :class="selectedId === doc.id ? 'bg-brand-soft/35' : 'hover:bg-tint-soft'"
              @click="selectDoc(doc.id)"
            >
              <div class="flex min-w-0 items-center gap-2.5">
                <span class="grid h-8 w-8 shrink-0 place-items-center rounded-[10px] bg-tint text-muted">
                  <component :is="typeIcon[doc.type] ?? FileText" :size="14" />
                </span>
                <div class="min-w-0">
                  <div class="flex items-center gap-1.5">
                    <p class="truncate text-[12px] text-subink">{{ doc.title }}</p>
                    <span
                      v-if="doc.id.startsWith('doc_seed')"
                      class="shrink-0 rounded-full bg-tint px-1.5 py-0.5 text-[9px] text-muted"
                    >
                      内置
                    </span>
                    <span
                      v-if="doc.graphStatus === 'extracting'"
                      class="inline-flex shrink-0 items-center gap-1 rounded-full bg-brand-soft px-1.5 py-0.5 text-[9px] text-brand"
                    >
                      <Loader2 :size="9" class="animate-spin" />
                      抽图中
                    </span>
                  </div>
                  <p class="mt-0.5 text-[9.5px] text-muted md:hidden">
                    {{ doc.type.toUpperCase() }} · {{ doc.chapter }} · {{ doc.chunkCount }} 分块 ·
                    被引用 {{ doc.citations }} 次
                  </p>
                </div>
              </div>
              <span class="hidden truncate text-[10px] text-muted md:block">{{ doc.chapter }}</span>
              <span class="hidden font-mono text-[10px] text-muted md:block">{{ doc.chunkCount }}</span>
              <span
                class="hidden font-mono text-[10px] md:block"
                :class="doc.citations ? 'text-subink' : 'text-muted'"
              >
                {{ doc.citations }}
              </span>
              <span class="hidden text-[9.5px] md:block" :class="doc.quality.tone">
                {{ doc.quality.label }}
              </span>
              <span class="hidden items-center gap-1.5 text-[10px] text-muted md:flex">
                <span class="h-1.5 w-1.5 rounded-full" :class="statusTone[doc.status]" />
                {{ statusText[doc.status] }}
              </span>
              <span class="hidden font-mono text-[9.5px] text-muted md:block">
                {{ doc.updated }}
              </span>
              <ChevronRight
                :size="13"
                class="hidden shrink-0 md:block"
                :class="selectedId === doc.id ? 'text-brand' : 'text-muted'"
              />
            </li>
            <li v-if="!loading && !filteredDocs.length" class="px-5 py-10 text-center text-[11px] text-muted">
              {{ docList.length ? '当前筛选条件下没有匹配的文档。' : '还没有文档，上传一份课件试试。' }}
            </li>
          </ul>
        </section>
      </div>

      <section
        ref="previewPanelRef"
        class="surface flex flex-col overflow-hidden xl:sticky xl:top-4 xl:max-h-[calc(100vh-104px)]"
      >
        <header class="flex items-center justify-between border-b border-line px-4 py-3">
          <div class="flex items-center gap-1.5">
            <Layers :size="13" class="text-muted" />
            <h2 class="text-[11.5px] font-medium">切片预览</h2>
          </div>
          <button class="text-[9.5px] text-muted hover:text-subink" @click="loadChunks(false)">刷新</button>
        </header>

        <div class="border-b border-line px-4 py-3">
          <div v-if="renamingDocId === selected.id" class="flex items-center gap-1.5">
            <input
              v-model="renameDraft"
              class="h-7 min-w-0 flex-1 rounded-lg border border-brand/50 bg-surface px-2 text-[11.5px] text-ink outline-none"
              maxlength="120"
              @keydown.enter="saveRename"
              @keydown.escape="renamingDocId = ''"
            />
            <button
              type="button"
              class="icon-btn h-7 w-7 text-brand"
              :disabled="savingRename"
              aria-label="确认重命名"
              @click="saveRename"
            >
              <Check :size="13" />
            </button>
            <button
              type="button"
              class="icon-btn h-7 w-7 text-muted"
              aria-label="取消重命名"
              @click="renamingDocId = ''"
            >
              <X :size="13" />
            </button>
          </div>
          <div v-else class="flex items-center justify-between gap-2">
            <p class="truncate text-[11.5px] font-medium text-ink">{{ selected.title }}</p>
            <button
              v-if="isTeacher && selected.id && !selected.id.startsWith('doc_seed')"
              type="button"
              class="shrink-0 text-muted transition hover:text-ink"
              title="重命名文档"
              aria-label="重命名文档"
              @click="startRename"
            >
              <Pencil :size="11.5" />
            </button>
          </div>
          <p class="mt-0.5 text-[9.5px] text-muted">
            {{ selected.chunkCount }} 个分块 · {{ selected.size }} · {{ selected.chapter }} ·
            <template v-if="selected.graphStatus === 'extracting'">图谱后台抽取中…</template>
            <template v-else>图谱 {{ selected.graphNodes }} 个节点</template>
          </p>
          <div v-if="isTeacher && selected.id" class="mt-2 flex items-center gap-2">
            <span class="shrink-0 text-[9.5px] text-muted">所属章节</span>
            <select
              :value="selected.chapterId"
              :disabled="savingChapter"
              aria-label="修改文档所属章节"
              class="h-7 min-w-0 flex-1 rounded-lg border border-line bg-surface px-2 text-[10.5px] text-subink outline-none focus:border-brand/50"
              @change="updateChapter"
            >
              <option value="">未挂章节</option>
              <option v-for="chapter in chapters" :key="chapter.id" :value="chapter.id">
                {{ chapter.title }}
              </option>
            </select>
          </div>
          <p
            v-if="selected.graphStatus === 'failed' && selected.graphError"
            class="mt-1.5 text-[9.5px] leading-relaxed text-warn"
          >
            {{ selected.graphError }}
          </p>
          <div class="mt-2 flex items-center gap-1.5 text-[9.5px] text-muted">
            <Quote :size="11" />
            <span>
              被 {{ selected.citations }} 个提问引用 · 命中
              {{ citationInfo?.chunk_total ?? 0 }} 个分块
            </span>
            <span
              v-if="selected.graphStatus === 'extracting'"
              class="ml-auto inline-flex shrink-0 items-center gap-1 text-brand"
            >
              <Loader2 :size="10" class="animate-spin" />
              抽取中
            </span>
            <RouterLink
              v-else-if="selected.graphNodes"
              :to="{ path: '/graph', query: { scope: `doc:${selected.id}` } }"
              class="ml-auto shrink-0 text-brand hover:underline"
            >
              查看图谱
            </RouterLink>
          </div>
        </div>

        <div
          v-if="highlightChunk"
          class="flex items-center gap-1.5 border-b border-line px-4 py-2 text-[9.5px]"
          :class="highlightMatched ? 'bg-brand-soft/25 text-brand' : 'bg-warn/10 text-warn'"
        >
          <CornerDownRight :size="11" />
          {{
            highlightMatched
              ? '已定位并展开高亮目标原文切片'
              : '未在当前文档中找到该切片，已展示文档开头段落'
          }}
        </div>

        <div class="min-h-0 flex-1 overflow-y-auto p-3">
          <div class="mb-2 flex items-center justify-between gap-1.5 px-1 text-[9.5px] text-muted">
            <span class="flex items-center gap-1.5">
              <BookMarked :size="11" />
              已映射到原文
            </span>
            <span v-if="chunkTotal" class="font-mono">
              已显示 {{ chunkList.length }} / {{ chunkTotal }} 段
            </span>
          </div>
          <div v-if="!chunkList.length" class="px-1 py-8 text-center text-[10.5px] text-muted">
            {{ loading ? '正在加载切片…' : '这份文档还没有可预览的分块。' }}
          </div>
          <div v-else class="flex flex-col gap-2">
            <article
              v-for="chunk in chunkList"
              :key="chunk.id"
              :data-chunk="chunk.id"
              class="rounded-xl border bg-surface px-3 py-2.5 transition-colors hover:border-line-strong"
              :class="
                highlightChunk === chunk.id
                  ? 'border-brand/60 bg-brand-soft/30 shadow-[0_0_0_1px_rgba(37,99,235,0.12)]'
                  : 'border-line'
              "
            >
              <div class="flex items-center justify-between gap-2">
                <span class="truncate rounded-full bg-brand-soft px-1.5 py-0.5 text-[9px] text-brand">
                  #{{ chunk.ordinal + 1 }} · {{ chunk.topic }}
                </span>
                <span
                  v-if="citedChunks[chunk.id]"
                  class="shrink-0 rounded-full bg-tint px-1.5 py-0.5 font-mono text-[9px] text-subink"
                >
                  引用 {{ citedChunks[chunk.id] }}
                </span>
              </div>
              <p
                class="mt-1.5 whitespace-pre-wrap text-[10.5px] leading-[1.65] text-subink"
                :class="expandedChunks[chunk.id] ? '' : 'line-clamp-4'"
              >
                {{ chunk.text }}
              </p>
              <div class="mt-1.5 flex items-center justify-between gap-2">
                <span class="truncate font-mono text-[8.5px] text-muted">{{ chunk.id }}</span>
                <button
                  v-if="chunk.text.length > 140"
                  type="button"
                  class="shrink-0 text-[9.5px] text-brand hover:underline"
                  @click="toggleChunkExpand(chunk.id)"
                >
                  {{ expandedChunks[chunk.id] ? '收起' : '展开全文' }}
                </button>
              </div>
            </article>
            <button
              v-if="chunkOffset < chunkTotal"
              type="button"
              class="mt-1 rounded-xl border border-line bg-tint-soft py-2 text-[10.5px] text-subink transition-colors hover:border-line-strong hover:text-ink disabled:opacity-50"
              :disabled="loadingMoreChunks"
              @click="loadChunks(true)"
            >
              {{ loadingMoreChunks ? '加载中…' : `加载更多分块（剩余 ${chunkTotal - chunkOffset} 段）` }}
            </button>
          </div>
        </div>

        <div class="border-t border-line px-4 py-3">
          <div class="flex items-center justify-between text-[9.5px] text-muted">
            <span>被这些提问引用</span>
            <span class="font-mono">{{ citationInfo?.run_total ?? 0 }} 个</span>
          </div>
          <p v-if="citationsLoading" class="mt-2 text-[10px] text-muted">正在读取引用记录…</p>
          <p v-else-if="!citationInfo?.items.length" class="mt-2 text-[10px] text-muted">
            还没有问答引用过这份材料。
          </p>
          <div v-else class="mt-2 flex flex-col gap-1.5">
            <RouterLink
              v-for="hit in citationInfo.items"
              :key="hit.run_id"
              :to="{ path: '/chat', query: { q: hit.question } }"
              class="group rounded-lg border border-line px-2.5 py-1.5 transition-colors hover:border-line-strong"
            >
              <p class="line-clamp-2 text-[10px] leading-[1.55] text-subink group-hover:text-ink">
                {{ hit.question }}
              </p>
              <p class="mt-1 truncate font-mono text-[8.5px] text-muted">
                {{ formatDay(hit.created_at) }} · 命中 {{ hit.hit_chunks }} 个分块
              </p>
            </RouterLink>
          </div>
        </div>

        <div class="border-t border-line p-3">
          <button
            class="pill-btn h-8 w-full justify-center border border-line bg-tint-soft text-[10.5px] text-subink hover:border-line-strong"
            @click="loadChunks(false)"
          >
            <RefreshCw :size="12" />
            重新读取该文档切片
          </button>
          <button
            v-if="isTeacher && selected.id && !selected.id.startsWith('doc_seed')"
            class="pill-btn mt-2 h-8 w-full justify-center border border-line bg-tint-soft text-[10.5px] text-subink hover:border-line-strong disabled:opacity-50"
            :disabled="extractingGraph"
            @click="reextractGraph"
          >
            <Waypoints :size="12" />
            {{ extractingGraph ? '正在抽取图谱…' : '重新抽取图谱' }}
          </button>
          <div
            v-if="isTeacher && selected.id && !selected.id.startsWith('doc_seed')"
            class="mt-2"
          >
            <div v-if="confirmDeleteDocId === selected.id" class="flex items-center gap-1.5">
              <button
                class="pill-btn h-8 flex-1 justify-center bg-danger text-[10.5px] text-white hover:opacity-90 disabled:opacity-50"
                :disabled="deleting"
                @click="removeSelected"
              >
                {{ deleting ? '正在删除…' : '确认移除文档与索引' }}
              </button>
              <button
                class="pill-btn h-8 border border-line bg-surface px-3 text-[10.5px] text-muted hover:text-ink"
                @click="confirmDeleteDocId = ''"
              >
                取消
              </button>
            </div>
            <button
              v-else
              class="pill-btn h-8 w-full justify-center border border-line bg-tint-soft text-[10.5px] text-[#E36A6A] hover:border-[#E36A6A]/40 disabled:opacity-50"
              :disabled="deleting"
              @click="removeSelected"
            >
              {{ deleting ? '正在删除…' : '删除这份文档' }}
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
