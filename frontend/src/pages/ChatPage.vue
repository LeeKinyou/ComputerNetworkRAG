<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Activity,
  ArrowDown,
  ArrowUp,
  AtSign,
  Check,
  ChevronDown,
  Circle,
  Copy,
  Download,
  Eye,
  FileText,
  ListChecks,
  Package,
  Pencil,
  PenLine,
  Plus,
  Quote,
  RefreshCw,
  Search,
  ShieldAlert,
  Sparkles,
  Square,
  StickyNote,
  Trash2,
  Wrench,
  X,
} from 'lucide-vue-next'
import {
  artifactLabel,
  type Artifact,
  type CalcCard,
  type PendingApproval,
  type PlanItem,
  type SourceRef,
  type TaskStatus,
  type TaskStep,
} from '@/types/course'
import { renderMarkdown } from '@/utils/markdown'
import {
  ApiError,
  api,
  streamRunEvents,
  type Card,
  type DocumentSummary,
  type Evidence,
  type RunEventPayload,
  type SessionRunDto,
  type SessionSummary,
  type StudyNoteDto,
} from '@/api/client'
import { useAuth } from '@/composables/useAuth'
import { useStudent } from '@/composables/useStudent'

interface ChatTurn {
  id: string
  question: string
  mode: 'rag' | 'agent'
  status: TaskStatus
  createdAt: string
  plan: PlanItem[]
  steps: TaskStep[]
  artifacts: Artifact[]
  sources: SourceRef[]
  answer: string
  streaming: string
  calc?: CalcCard
  pending?: PendingApproval | null
  lastSeq?: number
  elapsedMs?: number
}

interface ChatThread {
  id: string
  title: string
  mode: 'rag' | 'agent'
  status: TaskStatus
  createdAt: string
  group: '今天' | '本周' | '更早'
  runCount: number
  turns: ChatTurn[]
  loaded: boolean
}

interface RefOption {
  kind: 'concept' | 'document'
  id: string
  label: string
  chapterId?: string | null
  insertText: string
}

const COURSE_ID = 'course_cn'
const route = useRoute()
const router = useRouter()
const { currentKey } = useStudent()
const { user, isTeacherAccount } = useAuth()
/** 教师问答与笔记归属教师本人账号，不借壳写入学生记录。 */
const chatOwnerKey = computed(() =>
  isTeacherAccount.value ? user.value?.user_key || 'teacher' : currentKey.value,
)

const threads = ref<ChatThread[]>([])
const selectedId = ref('')
const activeTurnId = ref('')
const draft = ref(true)
const loadingSessions = ref(false)
const loadError = ref('')
const input = ref(typeof route.query.q === 'string' ? route.query.q : '')
const textareaRef = ref<HTMLTextAreaElement | null>(null)
const threadScrollRef = ref<HTMLDivElement | null>(null)

const tab = ref<'plan' | 'artifact' | 'source'>('plan')
const stepsOpenByTurn = reactive<Record<string, boolean>>({})
const prefixByTurn = reactive<Record<string, number>>({})
const toast = ref('')
const savedRunIds = ref<Set<string>>(new Set())
const savingRunId = ref('')
const mode = ref<'rag' | 'agent'>(route.query.mode === 'rag' ? 'rag' : 'agent')
const streaming = ref(false)
const cancelling = ref(false)
const activeController = ref<AbortController | null>(null)
const activeRunId = ref('')
const userScrolledUp = ref(false)

/** 会话重命名 / 删除状态 */
const editingSessionId = ref('')
const editingTitle = ref('')
const confirmDeleteSessionId = ref('')

/** 真实课程元数据：用于章节归属展示、「去练相关题」匹配与 `@` 引用选择器。 */
const chapterTitles = ref<Record<string, string>>({})
const docChapterMap = ref<Record<string, string | null>>({})
const conceptIndex = ref<{ id: string; name: string; chapterId: string | null }[]>([])
const refOptions = ref<RefOption[]>([])
const refPickerOpen = ref(false)
const refKeyword = ref('')
const refActiveIndex = ref(0)
const refSearchInputRef = ref<HTMLInputElement | null>(null)
const refPickerEl = ref<HTMLDivElement | null>(null)
const atTriggerPos = ref<number | null>(null)

const tabs = [
  { key: 'plan' as const, label: '计划', icon: ListChecks },
  { key: 'artifact' as const, label: '产物', icon: Package },
  { key: 'source' as const, label: '来源', icon: Quote },
]

/** 手机上左右两栏收进抽屉：任务列表一份，计划/产物/来源一份。 */
const mobilePanel = ref<'' | 'tasks' | 'detail'>('')

function openTasks() {
  mobilePanel.value = 'tasks'
}

function openDetail(key: 'plan' | 'artifact' | 'source' = tab.value) {
  tab.value = key
  mobilePanel.value = 'detail'
}

const groups = computed(() => {
  const order: ('今天' | '本周' | '更早')[] = ['今天', '本周', '更早']
  const map = new Map<string, ChatThread[]>()
  for (const label of order) map.set(label, [])
  for (const t of threads.value) {
    map.get(t.group)?.push(t)
  }
  return order
    .map((label) => [label, map.get(label) ?? []] as const)
    .filter(([, list]) => list.length > 0)
})

const activeThread = computed(() => threads.value.find((t) => t.id === selectedId.value) ?? null)

const activeTurn = computed<ChatTurn | null>(() => {
  const thread = activeThread.value
  if (!thread || !thread.turns.length) return null
  return thread.turns.find((item) => item.id === activeTurnId.value) ?? thread.turns[thread.turns.length - 1]
})

const totalMs = computed(() => activeTurn.value?.steps.reduce((sum, step) => sum + (step.ms ?? 0), 0) ?? 0)
const docCount = computed(() => new Set((activeTurn.value?.sources ?? []).map((item) => item.doc)).size)

const activeChapterLabel = computed(() => {
  const turn = activeTurn.value
  if (!turn) return ''
  for (const source of turn.sources) {
    if (!source.documentId) continue
    const chapterId = docChapterMap.value[source.documentId]
    if (chapterId && chapterTitles.value[chapterId]) return chapterTitles.value[chapterId]
  }
  return ''
})

const filteredRefs = computed(() => {
  const q = refKeyword.value.trim().toLowerCase()
  const docs = refOptions.value.filter(
    (item) => item.kind === 'document' && (!q || item.label.toLowerCase().includes(q)),
  )
  const concepts = refOptions.value.filter(
    (item) => item.kind === 'concept' && (!q || item.label.toLowerCase().includes(q)),
  )
  if (q) return [...concepts, ...docs].slice(0, 12)
  // 未输关键词时文档和知识点各展示 6 条，防止前 10 条全被文档占满
  return [...docs.slice(0, 6), ...concepts.slice(0, 6)]
})

watch(refKeyword, () => {
  refActiveIndex.value = 0
})

function renderMd(text: string): string {
  return renderMarkdown(text)
}

function turnTotalMs(turn: ChatTurn): number {
  if (typeof turn.elapsedMs === 'number' && turn.elapsedMs > 0) return turn.elapsedMs
  return turn.steps.reduce((sum, step) => sum + (step.ms ?? 0), 0)
}

function formatDuration(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`
  return `${ms}ms`
}

function turnToolCount(turn: ChatTurn): number {
  return turn.steps.filter((step) => step.kind === 'action').length
}

function ipToInt(ip: string): number {
  return ip.split('.').reduce((acc, part) => ((acc << 8) + Number(part)) >>> 0, 0) >>> 0
}

function intToIp(n: number): string {
  return [24, 16, 8, 0].map((shift) => (n >>> shift) & 255).join('.')
}

function calcPrefix(turn: ChatTurn): number {
  return prefixByTurn[turn.id] ?? turn.calc?.prefix ?? 27
}

function setCalcPrefix(turn: ChatTurn, nextPrefix: number) {
  prefixByTurn[turn.id] = Math.min(30, Math.max(8, nextPrefix))
}

function calcOf(turn: ChatTurn) {
  const p = calcPrefix(turn)
  const ipStr = turn.calc?.ip ?? '192.168.10.137'
  const ip = ipToInt(ipStr)
  const mask = p >= 32 ? 0xffffffff : (0xffffffff << (32 - p)) >>> 0
  const network = (ip & mask) >>> 0
  const broadcast = (network | (~mask >>> 0)) >>> 0
  const size = 2 ** (32 - p)
  const usable = p === 31 ? 2 : p === 32 ? 1 : Math.max(size - 2, 0)
  return {
    ip: ipStr,
    prefix: p,
    network: intToIp(network),
    broadcast: p >= 31 ? '无广播地址' : intToIp(broadcast),
    first: p >= 31 ? intToIp(network) : intToIp((network + 1) >>> 0),
    last: p === 32 ? intToIp(network) : p === 31 ? intToIp(broadcast) : intToIp((broadcast - 1) >>> 0),
    usable,
    block: size,
  }
}

function blocksOf(turn: ChatTurn) {
  const info = calcOf(turn)
  // /24 占满整个 C 类 0–255 块，无需再切分；/25–/30 在当前 /24 边界内按真实块位展示
  if (info.prefix < 25 || info.prefix > 30) return []
  const size = 2 ** (32 - info.prefix)
  const ipInt = ipToInt(info.ip)
  const base24 = (ipInt & 0xffffff00) >>> 0
  const totalBlocks = Math.floor(256 / size)
  const currentIdx = Math.floor(((ipInt - base24) >>> 0) / size)
  const windowSize = Math.min(4, totalBlocks)
  let startIdx = Math.max(0, currentIdx - Math.floor(windowSize / 2))
  if (startIdx + windowSize > totalBlocks) startIdx = Math.max(0, totalBlocks - windowSize)
  const activeNet = ipToInt(info.network)
  return Array.from({ length: windowSize }, (_, i) => {
    const addr = (base24 + (startIdx + i) * size) >>> 0
    return { label: intToIp(addr).split('.').pop() ?? '0', active: addr === activeNet }
  })
}

function notify(text: string) {
  toast.value = text
  window.setTimeout(() => {
    if (toast.value === text) toast.value = ''
  }, 2400)
}

function autoResize() {
  const el = textareaRef.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = `${Math.min(el.scrollHeight, 140)}px`
}

watch(input, () => {
  void nextTick(autoResize)
})

function scrollToBottom(force = false) {
  if (!force && userScrolledUp.value) return
  void nextTick(() => {
    const el = threadScrollRef.value
    if (el) {
      el.scrollTop = el.scrollHeight
      userScrolledUp.value = false
    }
  })
}

function onThreadScroll() {
  const el = threadScrollRef.value
  if (!el) return
  userScrolledUp.value = el.scrollHeight - el.scrollTop - el.clientHeight > 80
}

function abortActiveStream() {
  if (activeController.value) {
    activeController.value.abort()
    activeController.value = null
  }
  activeRunId.value = ''
  streaming.value = false
  cancelling.value = false
}

async function stopStreaming() {
  const runId = activeRunId.value
  if (!runId || cancelling.value) return
  cancelling.value = true
  try {
    const q = chatOwnerKey.value ? `?user_key=${chatOwnerKey.value}` : ''
    await api.post(`/runs/${runId}/cancel${q}`)
  } catch {
    // 即使取消接口失败也立即断开本地 SSE，释放输入框
  } finally {
    const turn = activeTurn.value
    const thread = activeThread.value
    if (turn && turn.id === runId && turn.status === 'running') {
      turn.status = 'done'
      if (!turn.answer && turn.streaming) turn.answer = `${turn.streaming}\n\n（已手动停止生成）`
      else if (!turn.answer) turn.answer = '已手动停止本次回答。'
      turn.streaming = ''
      if (thread) thread.status = 'done'
    }
    abortActiveStream()
    notify('已停止生成')
  }
}

function newTask() {
  abortActiveStream()
  mobilePanel.value = ''
  refPickerOpen.value = false
  draft.value = true
  selectedId.value = ''
  activeTurnId.value = ''
  input.value = ''
  if (route.query.q || route.query.session) {
    void router.replace({ path: '/chat', query: mode.value === 'rag' ? { mode: 'rag' } : {} })
  }
  void nextTick(() => {
    autoResize()
    textareaRef.value?.focus()
  })
}

async function loadCourseMeta() {
  try {
    const [chaptersRes, docsRes, graphRes] = await Promise.all([
      api.get<{ items: { id: string; title: string }[] }>(`/courses/${COURSE_ID}/chapters`),
      api.get<{ items: DocumentSummary[] }>(`/courses/${COURSE_ID}/documents`),
      api.get<{ nodes: { id: string; name: string; chapter_id?: string | null; source?: string }[] }>(
        `/courses/${COURSE_ID}/graph`,
      ),
    ])
    const chMap: Record<string, string> = {}
    for (const ch of chaptersRes.items ?? []) chMap[ch.id] = ch.title
    chapterTitles.value = chMap

    const dMap: Record<string, string | null> = {}
    const options: RefOption[] = []
    for (const doc of docsRes.items ?? []) {
      dMap[doc.id] = doc.chapter_id
      options.push({
        kind: 'document',
        id: doc.id,
        label: doc.title,
        chapterId: doc.chapter_id,
        insertText: `《${doc.title}》`,
      })
    }
    docChapterMap.value = dMap

    const concepts: { id: string; name: string; chapterId: string | null }[] = []
    for (const node of graphRes.nodes ?? []) {
      if (node.source !== 'document') {
        concepts.push({ id: node.id, name: node.name, chapterId: node.chapter_id ?? null })
      }
      options.push({
        kind: 'concept',
        id: node.id,
        label: node.name,
        chapterId: node.chapter_id ?? null,
        insertText: `「${node.name}」`,
      })
    }
    conceptIndex.value = concepts
    refOptions.value = options
  } catch {
    // 课程元信息只用于辅助展示与快捷引用，失败不影响主问答流程
  }
}

function openRefPicker(fromAtPos: number | null = null) {
  refPickerOpen.value = true
  atTriggerPos.value = fromAtPos
  refKeyword.value = ''
  refActiveIndex.value = 0
  if (!refOptions.value.length) void loadCourseMeta()
  void nextTick(() => refSearchInputRef.value?.focus())
}

function toggleRefPicker() {
  if (refPickerOpen.value) {
    refPickerOpen.value = false
    atTriggerPos.value = null
  } else {
    openRefPicker(null)
  }
}

function insertRef(option: RefOption) {
  const el = textareaRef.value
  const currentText = input.value
  let nextText: string
  let nextCursor: number
  if (atTriggerPos.value !== null && atTriggerPos.value >= 0 && atTriggerPos.value < currentText.length) {
    const before = currentText.slice(0, atTriggerPos.value)
    const after = currentText.slice(atTriggerPos.value + 1)
    nextText = `${before}${option.insertText} ${after}`
    nextCursor = before.length + option.insertText.length + 1
  } else if (el && typeof el.selectionStart === 'number') {
    const start = el.selectionStart
    const end = el.selectionEnd ?? start
    const before = currentText.slice(0, start)
    const after = currentText.slice(end)
    const spacer = before && !before.endsWith(' ') ? ' ' : ''
    nextText = `${before}${spacer}${option.insertText} ${after}`
    nextCursor = before.length + spacer.length + option.insertText.length + 1
  } else {
    const spacer = currentText && !currentText.endsWith(' ') ? ' ' : ''
    nextText = `${currentText}${spacer}${option.insertText} `
    nextCursor = nextText.length
  }
  input.value = nextText
  refPickerOpen.value = false
  atTriggerPos.value = null
  void nextTick(() => {
    if (textareaRef.value) {
      textareaRef.value.focus()
      textareaRef.value.setSelectionRange(nextCursor, nextCursor)
    }
  })
}

function onTextareaInput(event: Event) {
  const el = event.target as HTMLTextAreaElement
  const pos = el.selectionStart ?? input.value.length
  if (pos > 0 && input.value[pos - 1] === '@') {
    const prevChar = pos >= 2 ? input.value[pos - 2] : ''
    if (!prevChar || /\s/.test(prevChar)) {
      openRefPicker(pos - 1)
    }
  }
}

function onRefSearchKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    event.preventDefault()
    refPickerOpen.value = false
    atTriggerPos.value = null
    void nextTick(() => textareaRef.value?.focus())
    return
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    refActiveIndex.value = Math.min(refActiveIndex.value + 1, Math.max(0, filteredRefs.value.length - 1))
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    refActiveIndex.value = Math.max(refActiveIndex.value - 1, 0)
  } else if (event.key === 'Enter' && filteredRefs.value[refActiveIndex.value]) {
    event.preventDefault()
    insertRef(filteredRefs.value[refActiveIndex.value])
  }
}

function startRenameSession(thread: ChatThread) {
  editingSessionId.value = thread.id
  editingTitle.value = thread.title
  confirmDeleteSessionId.value = ''
}

async function saveRenameSession(thread: ChatThread) {
  const next = editingTitle.value.trim()
  editingSessionId.value = ''
  if (!next || next === thread.title) return
  try {
    await api.patch(`/chat-sessions/${thread.id}`, {
      title: next,
      user_key: chatOwnerKey.value || undefined,
    })
    thread.title = next
    notify('已重命名会话')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '重命名失败')
  }
}

async function removeSession(thread: ChatThread) {
  if (confirmDeleteSessionId.value !== thread.id) {
    confirmDeleteSessionId.value = thread.id
    return
  }
  confirmDeleteSessionId.value = ''
  try {
    const q = chatOwnerKey.value ? `?user_key=${chatOwnerKey.value}` : ''
    await api.del(`/chat-sessions/${thread.id}${q}`)
    if (selectedId.value === thread.id) abortActiveStream()
    threads.value = threads.value.filter((item) => item.id !== thread.id)
    if (selectedId.value === thread.id) {
      if (threads.value.length) await openThread(threads.value[0])
      else newTask()
    }
    notify('已删除会话')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '删除会话失败')
  }
}

async function loadSavedNotes() {
  try {
    const q = chatOwnerKey.value ? `&user_key=${chatOwnerKey.value}` : ''
    const res = await api.get<{ items: StudyNoteDto[] }>(`/notes?course_id=${COURSE_ID}${q}`)
    savedRunIds.value = new Set(
      (res.items ?? []).map((note) => note.run_id).filter((id): id is string => Boolean(id)),
    )
  } catch {
    savedRunIds.value = new Set()
  }
}

async function saveNote(turn: ChatTurn) {
  if (!turn.answer.trim() || savingRunId.value === turn.id) return
  if (savedRunIds.value.has(turn.id)) {
    notify('已保存过这条笔记，可在「我的 · 我的笔记」查看')
    return
  }
  savingRunId.value = turn.id
  try {
    await api.post<StudyNoteDto>('/notes', {
      course_id: COURSE_ID,
      run_id: turn.id,
      title: turn.question.slice(0, 80),
      content: turn.answer,
      user_key: chatOwnerKey.value || undefined,
    })
    const next = new Set(savedRunIds.value)
    next.add(turn.id)
    savedRunIds.value = next
    if (!turn.artifacts.some((item) => item.kind === 'note')) {
      turn.artifacts.push({
        id: `art_note_${turn.id}`,
        kind: 'note',
        title: turn.question.length > 24 ? `${turn.question.slice(0, 24)}…` : turn.question,
        summary: turn.answer.replace(/\s+/g, ' ').slice(0, 72),
        meta: '已保存到我的笔记',
        taskId: turn.id,
        createdAt: '刚刚',
      })
    }
    tab.value = 'artifact'
    notify('已保存到「我的 · 我的笔记」')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '保存笔记失败，请稍后重试')
  } finally {
    savingRunId.value = ''
  }
}

function practiceRelated(turn: ChatTurn) {
  const text = `${turn.question} ${turn.answer}`.toLowerCase()
  const matchedConcept = conceptIndex.value.find(
    (item) => item.name.length >= 2 && text.includes(item.name.toLowerCase()),
  )
  if (matchedConcept) {
    void router.push({ path: '/practice', query: { concept: matchedConcept.id } })
    return
  }
  for (const source of turn.sources) {
    if (!source.documentId) continue
    const chapterId = docChapterMap.value[source.documentId]
    if (chapterId) {
      void router.push({ path: '/practice', query: { chapter: chapterId } })
      return
    }
  }
  void router.push('/practice')
}

function copyAnswer(turn: ChatTurn) {
  if (!turn.answer) return
  void navigator.clipboard?.writeText(turn.answer)
  notify('已复制回答')
}

function exportArtifact(artifact: Artifact) {
  const turn = activeTurn.value
  if (!turn) return
  const lines = [
    `# ${artifact.title}`,
    '',
    `> 问题：${turn.question}`,
    '',
    turn.answer || artifact.summary,
  ]
  if (turn.calc) {
    const info = calcOf(turn)
    lines.push(
      '',
      '## 子网计算参数',
      `- 地址与前缀：${info.ip}/${info.prefix}`,
      `- 网络地址：${info.network}`,
      `- 广播地址：${info.broadcast}`,
      `- 可用主机范围：${info.first} – ${info.last}（${info.usable} 个，块大小 ${info.block}）`,
    )
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `${artifact.title.replace(/[\\/:*?"<>|]/g, '_')}.md`
  link.click()
  URL.revokeObjectURL(link.href)
  notify('已导出 Markdown')
}

function send() {
  const text = input.value.trim()
  if (!text || streaming.value) return
  void ask(text)
}

function onTextareaKeydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    send()
  }
}

/** Esc 收起移动端抽屉 / 引用选择器 */
function onKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (refPickerOpen.value) refPickerOpen.value = false
    else if (mobilePanel.value) mobilePanel.value = ''
  }
}

function applyQueryQuestion() {
  const q = typeof route.query.q === 'string' ? route.query.q.trim() : ''
  if (!q) return
  draft.value = true
  selectedId.value = ''
  activeTurnId.value = ''
  input.value = q
  if (route.query.mode === 'rag' || route.query.mode === 'agent') {
    mode.value = route.query.mode
  }
  void nextTick(() => {
    autoResize()
    textareaRef.value?.focus()
  })
}

function onDocumentClick(event: MouseEvent) {
  if (!refPickerOpen.value) return
  const target = event.target as Node | null
  if (refPickerEl.value && target && !refPickerEl.value.contains(target)) {
    refPickerOpen.value = false
    atTriggerPos.value = null
  }
}

onMounted(() => {
  void loadCourseMeta()
  void loadSavedNotes()
  void loadSessions()
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('mousedown', onDocumentClick)
})

onUnmounted(() => {
  abortActiveStream()
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('mousedown', onDocumentClick)
})

watch(
  () => route.query.q,
  () => applyQueryQuestion(),
)

watch(chatOwnerKey, () => {
  abortActiveStream()
  threads.value = []
  selectedId.value = ''
  activeTurnId.value = ''
  draft.value = true
  void loadSavedNotes()
  void loadSessions()
})

function statusOf(raw: string): TaskStatus {
  if (raw === 'waiting_user') return 'waiting_approval'
  if (raw === 'queued' || raw === 'running') return 'running'
  if (raw === 'failed') return 'failed'
  return 'done'
}

function timeOf(value: string): string {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '刚刚'
  const now = new Date()
  if (date.toDateString() === now.toDateString()) {
    return `今天 ${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`
  }
  return `${date.getMonth() + 1}/${date.getDate()}`
}

function groupOf(value: string): '今天' | '本周' | '更早' {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '今天'
  const now = new Date()
  if (date.toDateString() === now.toDateString()) return '今天'
  const diffDays = (now.getTime() - date.getTime()) / 86400000
  return diffDays < 7 ? '本周' : '更早'
}

function threadFromSession(item: SessionSummary): ChatThread | null {
  const run = item.last_run
  if (!run) return null
  return {
    id: item.id,
    title: item.title || run.question.slice(0, 24),
    mode: run.mode === 'rag' ? 'rag' : 'agent',
    status: statusOf(run.status),
    createdAt: timeOf(run.created_at),
    group: groupOf(run.created_at),
    runCount: item.run_count ?? 1,
    turns: [],
    loaded: false,
  }
}

async function loadSessions() {
  loadingSessions.value = true
  loadError.value = ''
  const hasIncomingQuery = typeof route.query.q === 'string' && Boolean(route.query.q.trim())
  try {
    const q = chatOwnerKey.value ? `&user_key=${chatOwnerKey.value}` : ''
    const result = await api.get<{ items: SessionSummary[] }>(
      `/chat-sessions?course_id=${COURSE_ID}${q}`,
    )
    const real = (result.items ?? [])
      .map(threadFromSession)
      .filter((item): item is ChatThread => item !== null)
    threads.value = real

    // 从图谱/错题本/练习页带问题跳过来时停在新建草稿态，不覆盖成旧会话
    if (hasIncomingQuery) {
      applyQueryQuestion()
      return
    }
    if (!real.length) {
      selectedId.value = ''
      activeTurnId.value = ''
      draft.value = true
      return
    }
    const querySession = typeof route.query.session === 'string' ? route.query.session : ''
    if (querySession && real.some((item) => item.id === querySession)) {
      selectedId.value = querySession
    } else if (!selectedId.value || threads.value.every((item) => item.id !== selectedId.value)) {
      selectedId.value = real[0].id
    }
    const target = threads.value.find((item) => item.id === selectedId.value)
    if (target) await openThread(target)
  } catch {
    threads.value = []
    selectedId.value = ''
    activeTurnId.value = ''
    draft.value = true
    loadError.value = '会话列表加载失败，请确认后端服务正在运行后重试。'
  } finally {
    loadingSessions.value = false
  }
}

function hydrateTurn(dto: SessionRunDto): ChatTurn {
  const turn = reactive<ChatTurn>({
    id: dto.run_id,
    question: dto.question,
    mode: dto.mode === 'rag' ? 'rag' : 'agent',
    status: statusOf(dto.status),
    createdAt: timeOf(dto.created_at),
    plan: [],
    steps: [],
    artifacts: [],
    sources: (dto.citations ?? []).map(toSource),
    answer: dto.answer_markdown || '',
    streaming: '',
    pending: dto.pending_input,
    lastSeq: dto.latest_seq,
  })
  turn.artifacts = (dto.cards ?? []).map((card, index) => toArtifact(card, index, turn))
  const calcCard = (dto.cards ?? []).find((card) => card.type === 'calculation')
  if (calcCard?.data) {
    turn.calc = calcCard.data as unknown as CalcCard
    prefixByTurn[turn.id] = Number(calcCard.data.prefix ?? 27)
  }
  for (const step of dto.steps ?? []) {
    applyEvent(turn, step.type, step.payload)
  }
  if (savedRunIds.value.has(turn.id) && !turn.artifacts.some((item) => item.kind === 'note')) {
    turn.artifacts.push({
      id: `art_note_${turn.id}`,
      kind: 'note',
      title: turn.question.length > 24 ? `${turn.question.slice(0, 24)}…` : turn.question,
      summary: turn.answer.replace(/\s+/g, ' ').slice(0, 72),
      meta: '已保存到我的笔记',
      taskId: turn.id,
      createdAt: turn.createdAt,
    })
  }
  return turn
}

async function openThread(thread: ChatThread) {
  abortActiveStream()
  mobilePanel.value = ''
  draft.value = false
  selectedId.value = thread.id
  mode.value = thread.mode
  tab.value = 'plan'
  if (route.query.session !== thread.id || route.query.q) {
    void router.replace({ path: '/chat', query: { session: thread.id } })
  }
  try {
    const q = chatOwnerKey.value ? `?user_key=${chatOwnerKey.value}` : ''
    const result = await api.get<{ items: SessionRunDto[] }>(
      `/chat-sessions/${thread.id}/runs${q}`,
    )
    thread.turns = (result.items ?? []).map(hydrateTurn)
    thread.runCount = thread.turns.length
    thread.loaded = true
    const last = thread.turns[thread.turns.length - 1]
    if (last) {
      thread.status = last.status
      activeTurnId.value = last.id
    }
    scrollToBottom(true)
    // 若刷新页面时最后一轮仍在后台运行，自动续接 SSE 流
    if (last && last.status === 'running') {
      streaming.value = true
      try {
        await follow(thread, last, last.id, last.lastSeq ?? 0)
      } catch {
        // 续接失败保持当前状态
      } finally {
        streaming.value = false
      }
    }
  } catch {
    notify('这次任务的对话记录没能加载')
  }
}

async function ask(text: string) {
  refPickerOpen.value = false
  const isNewSession = draft.value || !activeThread.value
  let thread = activeThread.value

  if (isNewSession) {
    try {
      const created = await api.post<{ id: string; title: string }>('/chat-sessions', {
        course_id: COURSE_ID,
        title: text.length > 26 ? `${text.slice(0, 26)}…` : text,
        user_key: chatOwnerKey.value || undefined,
      })
      thread = reactive<ChatThread>({
        id: created.id,
        title: created.title,
        mode: mode.value,
        status: 'running',
        createdAt: '刚刚',
        group: '今天',
        runCount: 0,
        turns: [],
        loaded: true,
      })
      threads.value.unshift(thread)
      selectedId.value = thread.id
      draft.value = false
    } catch {
      notify('后端未连接，请先确认服务在运行')
      return
    }
  }

  if (!thread) return

  const turn = reactive<ChatTurn>({
    id: `pending_${Date.now()}`,
    question: text,
    mode: mode.value,
    status: 'running',
    createdAt: '刚刚',
    plan: [],
    steps: [],
    artifacts: [],
    sources: [],
    answer: '',
    streaming: '',
  })
  thread.turns.push(turn)
  thread.runCount = thread.turns.length
  thread.status = 'running'
  thread.mode = mode.value
  thread.createdAt = '刚刚'
  activeTurnId.value = turn.id
  input.value = ''
  streaming.value = true
  userScrolledUp.value = false
  const startedAt = performance.now()
  scrollToBottom(true)
  if (route.query.q || route.query.session !== thread.id) {
    void router.replace({ path: '/chat', query: { session: thread.id } })
  }

  try {
    const accepted = await api.post<{ run_id: string }>(
      `/chat-sessions/${thread.id}/runs`,
      { message: text, mode: mode.value, user_key: chatOwnerKey.value || undefined },
    )
    turn.id = accepted.run_id
    activeTurnId.value = accepted.run_id
    await follow(thread, turn, accepted.run_id, 0)
    turn.elapsedMs = Math.max(1, Math.round(performance.now() - startedAt))
  } catch (error) {
    turn.status = 'failed'
    thread.status = 'failed'
    turn.answer = error instanceof ApiError ? error.message : '提问失败，请稍后重试'
  } finally {
    streaming.value = false
    scrollToBottom()
  }
}

async function follow(thread: ChatThread, turn: ChatTurn, runId: string, afterSeq: number) {
  abortActiveStream()
  const controller = new AbortController()
  activeController.value = controller
  activeRunId.value = runId
  streaming.value = true
  try {
    await streamRunEvents(
      runId,
      (type, payload) => {
        turn.lastSeq = payload.seq
        applyEvent(turn, type, payload)
        thread.status = turn.status
        if (type === 'token' || type === 'final') scrollToBottom()
        if (type === 'input.required') controller.abort()
      },
      { afterSeq, signal: controller.signal, userKey: chatOwnerKey.value || undefined },
    )
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') return
    throw error
  } finally {
    if (activeController.value === controller) {
      activeController.value = null
      activeRunId.value = ''
    }
  }
}

async function decide(turn: ChatTurn, approved: boolean) {
  const thread = activeThread.value
  const pending = turn.pending
  if (!thread || !pending || streaming.value) return
  streaming.value = true
  try {
    const q = chatOwnerKey.value ? `?user_key=${chatOwnerKey.value}` : ''
    await api.post(`/runs/${turn.id}/inputs${q}`, {
      input_id: pending.input_id,
      approved,
    })
    turn.pending = null
    turn.status = 'running'
    thread.status = 'running'
    await follow(thread, turn, turn.id, turn.lastSeq ?? 0)
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '审批提交失败')
  } finally {
    streaming.value = false
  }
}

function toSource(item: Evidence): SourceRef {
  const locator = [
    ...(item.locator?.section_path ?? []),
    item.locator?.page ? `第 ${item.locator.page} 页` : '',
  ]
    .filter(Boolean)
    .join(' · ')
  return {
    id: item.chunk_id,
    chunkId: item.chunk_id,
    documentId: item.document_id,
    doc: item.title,
    locator: locator || '课程原文',
    score: Number(item.score ?? 0),
    text: item.excerpt ?? '',
    carriedOver: Boolean(item.carried_over),
  }
}

function locateSource(source: SourceRef) {
  if (!source.documentId) {
    notify(`已定位到 ${source.locator}`)
    return
  }
  void router.push({
    path: '/documents',
    query: { doc: source.documentId, chunk: source.chunkId },
  })
}

function toArtifact(card: Card, index: number, turn: ChatTurn): Artifact {
  const isCalc = card.type === 'calculation'
  const data = card.data ?? {}
  return {
    id: `art_${turn.id}_${index}`,
    kind: isCalc ? 'calc' : 'answer',
    title: card.title ?? (isCalc ? '子网计算结果' : '本次回答'),
    summary: isCalc
      ? `网络 ${data.network_address ?? ''} · 可用 ${data.usable_host_count ?? 0} 个主机`
      : '来自本次回答',
    meta: card.tool,
    taskId: turn.id,
    createdAt: turn.createdAt,
  }
}

const TOOL_LABELS: Record<string, string> = {
  search_course: '检索课程资料',
  subnet: 'IPv4 子网计算',
}

function formatActionDetail(tool: string, rawInput: unknown): string {
  const inputObj = (rawInput && typeof rawInput === 'object' ? rawInput : {}) as Record<string, unknown>
  if (tool === 'search_course' && inputObj.query) {
    return `关键词：${String(inputObj.query).slice(0, 60)}`
  }
  if (tool === 'subnet' && inputObj.ip) {
    return `地址：${inputObj.ip}/${inputObj.prefix ?? 24}`
  }
  return ''
}

function advancePlan(turn: ChatTurn, stepKey: string, markDone = false) {
  if (!turn.plan.length) return
  const idx = turn.plan.findIndex((p) => p.id === stepKey)
  if (idx < 0) return
  turn.plan = turn.plan.map((item, i) => {
    if (i < idx) return { ...item, state: 'done' as const }
    if (i === idx) return { ...item, state: markDone ? ('done' as const) : ('active' as const) }
    if (markDone && i === idx + 1) return { ...item, state: 'active' as const }
    return item
  })
}

function applyEvent(turn: ChatTurn, type: string, payload: RunEventPayload) {
  switch (type) {
    case 'step_start':
      turn.steps.push({
        id: `s${payload.seq}`,
        kind: 'thought',
        title: String(payload.title ?? '理解问题'),
        detail: String(payload.detail ?? ''),
      })
      break
    case 'plan':
      turn.plan = ((payload.items as { id: string; goal: string }[] | undefined) ?? []).map(
        (item, index) => ({
          id: item.id,
          label: item.goal,
          state: index === 0 ? 'done' : index === 1 ? 'active' : 'todo',
        }),
      )
      break
    case 'action': {
      const rawTool = String(payload.tool ?? 'tool')
      if (rawTool === 'search_course') advancePlan(turn, 'retrieve')
      else if (rawTool === 'subnet') advancePlan(turn, 'calculate')
      turn.steps.push({
        id: `s${payload.seq}`,
        kind: 'action',
        title: TOOL_LABELS[rawTool] ?? rawTool,
        detail: formatActionDetail(rawTool, payload.input),
        status: 'ok',
      })
      break
    }
    case 'observation': {
      const rawTool = String(payload.tool ?? '')
      if (rawTool === 'search_course') advancePlan(turn, 'retrieve', true)
      else if (rawTool === 'subnet') advancePlan(turn, 'calculate', true)
      const summary = payload.summary
        ? String(payload.summary)
        : payload.error_code
          ? `返回 ${payload.error_code}`
          : '工具返回结果'
      const boost = Array.isArray(payload.profile_boost) ? payload.profile_boost.length : 0
      const detail: string[] = []
      if (payload.elapsed_ms) detail.push(`耗时 ${payload.elapsed_ms}ms`)
      if (boost) detail.push(`薄弱章节加权 ${boost} 个`)
      turn.steps.push({
        id: `s${payload.seq}`,
        kind: 'observation',
        title: summary.length > 48 ? `${summary.slice(0, 48)}…` : summary,
        detail: detail.join(' · ') || TOOL_LABELS[rawTool] || rawTool,
        ms: Number(payload.elapsed_ms ?? 0),
        status: payload.status === 'error' ? 'failed' : 'ok',
      })
      break
    }
    case 'token':
      turn.streaming = (turn.streaming ?? '') + String(payload.text ?? '')
      break
    case 'final': {
      turn.answer = String(payload.answer_markdown ?? '')
      turn.streaming = ''
      turn.status = statusOf(String(payload.status ?? 'completed'))
      turn.sources = ((payload.citations as Evidence[] | undefined) ?? []).map(toSource)
      turn.artifacts = ((payload.cards as Card[] | undefined) ?? []).map((card, index) =>
        toArtifact(card, index, turn),
      )
      const calcCard = ((payload.cards as Card[] | undefined) ?? []).find(
        (card) => card.type === 'calculation',
      )
      if (calcCard?.data) {
        turn.calc = calcCard.data as unknown as CalcCard
        prefixByTurn[turn.id] = Number(calcCard.data.prefix ?? 27)
      }
      turn.plan = turn.plan.map((item) => ({ ...item, state: 'done' as const }))
      break
    }
    case 'input.required':
      turn.status = 'waiting_approval'
      turn.pending = payload.pending_input as PendingApproval
      break
    case 'resumed':
      turn.status = 'running'
      if ('approved' in payload) turn.pending = null
      break
    case 'run.failed':
      turn.status = 'failed'
      turn.answer = String(payload.message ?? '运行失败，请重试')
      turn.plan = turn.plan.map((item) => (item.state === 'active' ? { ...item, state: 'todo' as const } : item))
      break
    case 'run.cancelled':
      turn.status = 'done'
      if (!turn.answer) turn.answer = '已取消本次操作'
      turn.plan = turn.plan.map((item) => (item.state === 'active' ? { ...item, state: 'todo' as const } : item))
      break
  }
}
</script>

<template>
  <div class="flex h-full min-h-0">
    <div
      v-if="mobilePanel"
      class="fixed inset-0 z-30 bg-ink/30 backdrop-blur-[2px] xl:hidden"
      @click="mobilePanel = ''"
    />

    <aside
      class="flex-col border-r border-line bg-shell"
      :class="
        mobilePanel === 'tasks'
          ? 'fixed inset-y-0 left-0 z-40 flex w-[82%] max-w-[320px] shadow-[0_0_40px_rgba(16,24,40,0.25)]'
          : 'hidden xl:flex xl:w-[232px] xl:shrink-0'
      "
    >
      <div class="flex h-12 items-center justify-between px-3.5">
        <span class="text-[11.5px] font-medium text-muted">任务</span>
        <div class="flex items-center gap-1">
          <button class="icon-btn" aria-label="新建任务" @click="newTask"><Plus :size="15" /></button>
          <button class="icon-btn xl:hidden" aria-label="关闭任务列表" @click="mobilePanel = ''">
            <X :size="16" />
          </button>
        </div>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        <div v-if="loadingSessions && !threads.length" class="px-3 py-8 text-center text-[11px] text-muted">
          正在加载任务…
        </div>
        <div v-else-if="loadError" class="px-3 py-6 text-center">
          <p class="text-[11px] leading-relaxed text-muted">{{ loadError }}</p>
          <button
            class="pill-btn mx-auto mt-3 h-7 border border-line bg-surface px-3 text-[10.5px] text-subink hover:border-line-strong"
            @click="loadSessions"
          >
            <RefreshCw :size="11" />
            重试
          </button>
        </div>
        <div v-else-if="!threads.length" class="px-3 py-8 text-center text-[11px] text-muted">
          还没有提问记录，输入问题开始第一个任务。
        </div>
        <div v-for="[group, list] in groups" :key="group" class="mb-3">
          <p class="px-2.5 pb-1 text-[9.5px] uppercase tracking-[0.08em] text-muted">{{ group }}</p>
          <div
            v-for="t in list"
            :key="t.id"
            class="group mb-0.5 rounded-xl px-2.5 py-2 transition-colors"
            :class="
              selectedId === t.id && !draft
                ? 'bg-surface shadow-[0_1px_2px_rgba(16,24,40,0.05)]'
                : 'hover:bg-surface/60'
            "
          >
            <div v-if="editingSessionId === t.id" class="flex items-center gap-1">
              <input
                v-model="editingTitle"
                type="text"
                class="h-7 min-w-0 flex-1 rounded-lg border border-brand/50 bg-surface px-2 text-[11.5px] text-ink outline-none"
                @keydown.enter="saveRenameSession(t)"
                @keydown.escape="editingSessionId = ''"
                @blur="saveRenameSession(t)"
              />
            </div>
            <div v-else class="flex items-start gap-1">
              <button
                type="button"
                class="flex min-w-0 flex-1 flex-col gap-1 text-left"
                @click="openThread(t)"
              >
                <div class="flex items-center gap-1.5">
                  <span
                    class="h-1.5 w-1.5 shrink-0 rounded-full"
                    :class="
                      t.status === 'done'
                        ? 'bg-success'
                        : t.status === 'waiting_approval'
                          ? 'bg-warn'
                          : t.status === 'failed'
                            ? 'bg-[#E36A6A]'
                            : 'animate-soft-pulse bg-brand'
                    "
                  />
                  <span
                    class="line-clamp-2 flex-1 text-[12px] leading-[1.45]"
                    :class="selectedId === t.id && !draft ? 'font-medium text-ink' : 'text-subink'"
                  >
                    {{ t.title }}
                  </span>
                </div>
                <div class="flex items-center gap-1.5 pl-3">
                  <span class="rounded-full bg-tint px-1.5 py-[1px] text-[9px] text-muted">
                    {{ t.mode === 'rag' ? '快速' : '深度' }}
                  </span>
                  <span v-if="t.runCount > 1" class="text-[9px] text-muted">{{ t.runCount }} 轮</span>
                  <span class="text-[9.5px] text-muted">{{ t.createdAt }}</span>
                  <span
                    v-if="t.status === 'waiting_approval'"
                    class="rounded-full bg-warn/12 px-1.5 py-[1px] text-[9px] text-warn"
                  >
                    待审批
                  </span>
                </div>
              </button>
              <div class="flex shrink-0 items-center gap-0.5 opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100">
                <button
                  type="button"
                  class="grid h-6 w-6 place-items-center rounded-md text-muted hover:bg-tint hover:text-ink"
                  aria-label="重命名会话"
                  title="重命名"
                  @click.stop="startRenameSession(t)"
                >
                  <Pencil :size="11" />
                </button>
                <button
                  type="button"
                  class="grid h-6 place-items-center rounded-md px-1 text-muted hover:bg-warn/10 hover:text-[#E36A6A]"
                  :class="confirmDeleteSessionId === t.id ? 'bg-warn/10 text-[#E36A6A]' : 'w-6'"
                  aria-label="删除会话"
                  :title="confirmDeleteSessionId === t.id ? '再点一次确认删除' : '删除'"
                  @click.stop="removeSession(t)"
                >
                  <span v-if="confirmDeleteSessionId === t.id" class="text-[9.5px]">确认</span>
                  <Trash2 v-else :size="11" />
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="border-t border-line p-2.5">
        <button
          class="flex w-full items-center justify-center gap-1.5 rounded-xl border border-dashed border-line-strong py-2 text-[11px] text-muted transition-colors hover:border-brand/40 hover:text-brand"
          @click="newTask"
        >
          <Plus :size="13" />
          新建任务
        </button>
      </div>
    </aside>

    <section class="flex min-w-0 flex-1 flex-col bg-surface">
      <header class="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-line px-3 sm:gap-3 sm:px-5">
        <div class="flex min-w-0 items-center gap-2">
          <span class="grid h-6 w-6 shrink-0 place-items-center rounded-[8px] bg-brand-soft text-brand">
            <Sparkles :size="13" />
          </span>
          <span class="truncate text-[12.5px] font-medium">
            {{ draft ? '新任务' : activeThread?.title ?? '新任务' }}
          </span>
          <span
            v-if="!draft && activeChapterLabel"
            class="hidden shrink-0 rounded-full border border-line px-2 py-0.5 text-[10px] text-muted md:inline"
          >
            {{ activeChapterLabel }}
          </span>
          <span
            v-if="!draft && activeThread?.status === 'waiting_approval'"
            class="shrink-0 rounded-full bg-warn/12 px-2 py-0.5 text-[10px] text-warn"
          >
            待审批
          </span>
        </div>
        <div class="flex shrink-0 items-center gap-1 rounded-full bg-tint p-0.5">
          <button
            class="rounded-full px-2 py-1 text-[10.5px] transition-colors sm:px-2.5"
            :class="mode === 'rag' ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-subink'"
            title="快速检索：直接查教材原文快速作答"
            @click="mode = 'rag'"
          >
            <span class="sm:hidden">快速</span>
            <span class="hidden sm:inline">快速检索</span>
          </button>
          <button
            class="rounded-full px-2 py-1 text-[10.5px] transition-colors sm:px-2.5"
            :class="mode === 'agent' ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-subink'"
            title="深度智能体：支持确定性子网计算器与多步推理"
            @click="mode = 'agent'"
          >
            <span class="sm:hidden">深度</span>
            <span class="hidden sm:inline">深度智能体</span>
          </button>
        </div>
      </header>

      <div
        ref="threadScrollRef"
        class="relative min-h-0 flex-1 overflow-y-auto px-3.5 py-4 sm:px-5 sm:py-5"
        @scroll="onThreadScroll"
      >
        <div v-if="draft || !activeThread" class="mx-auto flex h-full w-full max-w-[720px] flex-col justify-center pb-10">
          <div class="grid h-11 w-11 place-items-center rounded-[13px] bg-brand-soft text-brand">
            <Sparkles :size="20" />
          </div>
          <h2 class="mt-4 text-[19px] font-semibold tracking-tight">要解决哪个问题？</h2>
          <p class="mt-1.5 max-w-[480px] text-[12px] leading-relaxed text-muted">
            每次新建提问会保存为一个独立任务，支持在任务内多轮追问（如子网换前缀重算）；结论可存为笔记并定位课程原文。
          </p>
          <div class="mt-5 grid gap-2 sm:grid-cols-2">
            <button
              v-for="q in ['计算 192.168.10.137/27 的子网范围', 'TCP 为什么需要三次握手', '对比 CSMA/CD 与 CSMA/CA', 'CIDR 路由聚合怎么算']"
              :key="q"
              class="rounded-xl border border-line bg-tint-soft px-3.5 py-2.5 text-left text-[11.5px] text-subink transition-all hover:border-line-strong hover:bg-surface"
              @click="input = q; textareaRef?.focus()"
            >
              {{ q }}
            </button>
          </div>
        </div>

        <div v-else class="mx-auto flex w-full max-w-[800px] flex-col gap-5 pb-4">
          <div
            v-for="turn in activeThread.turns"
            :key="turn.id"
            class="-mx-3 flex flex-col gap-3 rounded-2xl p-3 ring-1 transition-colors"
            :class="
              activeThread.turns.length > 1 && activeTurn?.id === turn.id
                ? 'bg-tint-soft/35 ring-brand/15'
                : 'ring-transparent'
            "
            @click="activeTurnId = turn.id"
          >
            <div class="flex justify-end">
              <div class="max-w-[82%]">
                <div class="rounded-[16px] rounded-tr-[5px] bg-tint px-4 py-2.5 text-[12.5px] leading-relaxed text-subink whitespace-pre-wrap">
                  {{ turn.question }}
                </div>
                <div class="mt-1 text-right text-[10px] text-muted">{{ turn.createdAt }}</div>
              </div>
            </div>

            <div class="w-full">
              <div class="flex items-center gap-2 text-[10.5px] text-muted">
                <span class="grid h-5 w-5 place-items-center rounded-md bg-brand-soft text-brand">
                  <Sparkles :size="12" />
                </span>
                智能助教 · {{ turn.mode === 'rag' ? '检索模式' : '智能体模式' }}
                <span
                  v-if="activeThread.turns.length > 1 && activeTurn?.id === turn.id"
                  class="rounded-full bg-brand-soft px-1.5 py-0.5 text-[9.5px] text-brand"
                >
                  当前查看右栏
                </span>
              </div>

              <div
                v-if="turn.steps.length"
                class="mt-2.5 overflow-hidden rounded-xl border border-line bg-tint-soft"
              >
                <button
                  class="flex w-full items-center justify-between px-3.5 py-2.5 text-[11px] text-muted transition-colors hover:text-subink"
                  @click.stop="stepsOpenByTurn[turn.id] = !stepsOpenByTurn[turn.id]"
                >
                  <span class="flex items-center gap-1.5">
                    <Activity :size="12" />
                    {{ turn.steps.length }} 步 · {{ formatDuration(turnTotalMs(turn)) }} · {{ turnToolCount(turn) }} 次工具调用
                  </span>
                  <ChevronDown :size="13" :class="['transition-transform', stepsOpenByTurn[turn.id] ? 'rotate-180' : '']" />
                </button>

                <ol v-if="stepsOpenByTurn[turn.id]" class="relative flex flex-col gap-3 border-t border-line px-3.5 py-3 pl-8">
                  <span class="absolute bottom-4 left-[18px] top-4 w-px bg-line" />
                  <li v-for="s in turn.steps" :key="s.id" class="relative">
                    <span
                      class="absolute -left-[20px] top-0.5 grid h-3 w-3 place-items-center rounded-full border border-line bg-surface"
                    >
                      <span
                        class="h-1 w-1 rounded-full"
                        :class="s.kind === 'action' ? 'bg-brand' : s.kind === 'observation' ? 'bg-success' : s.kind === 'approval' ? 'bg-warn' : 'bg-line-strong'"
                      />
                    </span>
                    <div class="flex items-start justify-between gap-2">
                      <span class="flex items-center gap-1.5 text-[11px] font-medium text-subink">
                        <Wrench v-if="s.kind === 'action'" :size="11" class="text-brand" />
                        <Eye v-else-if="s.kind === 'observation'" :size="11" class="text-success" />
                        <ShieldAlert v-else-if="s.kind === 'approval'" :size="11" class="text-warn" />
                        <Sparkles v-else :size="11" class="text-muted" />
                        {{ s.title }}
                      </span>
                      <span v-if="s.ms" class="shrink-0 font-mono text-[9.5px] text-muted">{{ s.ms }}ms</span>
                    </div>
                    <p v-if="s.detail" class="mt-0.5 break-words text-[10.5px] leading-relaxed text-muted">
                      {{ s.detail }}
                    </p>
                  </li>
                </ol>
              </div>

              <div
                v-if="turn.status === 'waiting_approval'"
                class="mt-4 overflow-hidden rounded-xl border border-warn/35 bg-warn/8"
              >
                <div class="flex items-center gap-1.5 border-b border-warn/20 px-3.5 py-2.5 text-[11px] font-medium text-warn">
                  <ShieldAlert :size="13" />
                  这个动作需要你确认
                </div>
                <div class="px-3.5 py-3">
                  <p class="text-[12px] font-medium text-ink">
                    {{
                      turn.pending?.tool_call_id === 'reindex_course'
                        ? '重建课程索引'
                        : '需要确认的操作'
                    }}
                  </p>
                  <p class="mt-1 text-[10.5px] leading-relaxed text-muted">
                    {{ turn.pending?.prompt ?? '需要你确认' }}
                  </p>
                  <div class="mt-3 flex gap-2">
                    <button class="pill-btn h-8 bg-ink px-3 text-[11px] text-canvas" :disabled="streaming" @click.stop="decide(turn, true)">
                      <Check :size="12" />
                      批准
                    </button>
                    <button class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-muted" :disabled="streaming" @click.stop="decide(turn, false)">
                      拒绝
                    </button>
                  </div>
                </div>
              </div>

              <template v-else>
                <div
                  v-if="turn.status === 'failed'"
                  class="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[#E36A6A]/35 bg-[#E36A6A]/8 px-3.5 py-2.5 text-[12px] text-[#E36A6A]"
                >
                  <span>{{ turn.answer || '这次运行失败了，可以点击重试或调整提问。' }}</span>
                  <button
                    type="button"
                    class="pill-btn h-7 border border-[#E36A6A]/35 bg-surface px-2.5 text-[10.5px] text-subink hover:text-ink disabled:opacity-50"
                    :disabled="streaming"
                    @click.stop="ask(turn.question)"
                  >
                    <RefreshCw :size="11" />
                    重新发送
                  </button>
                </div>
                <div
                  v-else-if="turn.streaming"
                  class="answer-md mt-3 text-[13px] leading-[1.85] text-subink"
                  v-html="renderMd(turn.streaming)"
                />
                <div
                  v-else-if="turn.answer"
                  class="answer-md mt-3 text-[13px] leading-[1.85] text-subink"
                  v-html="renderMd(turn.answer)"
                />
                <p v-else class="mt-3 text-[13px] leading-[1.85] text-subink">正在读取课程资料…</p>

                <div v-if="turn.calc" class="mt-3.5 overflow-hidden rounded-xl border border-line bg-surface">
                  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-2.5">
                    <span class="text-[10.5px] font-medium text-subink">
                      地址空间试算 · {{ calcOf(turn).ip }} /{{ calcOf(turn).prefix }}
                    </span>
                    <div class="flex items-center gap-1.5">
                      <button
                        class="grid h-6 w-6 place-items-center rounded-lg border border-line text-muted hover:border-line-strong disabled:opacity-35"
                        :disabled="calcPrefix(turn) <= 8"
                        @click.stop="setCalcPrefix(turn, calcPrefix(turn) - 1)"
                      >
                        <span class="text-[13px] leading-none">−</span>
                      </button>
                      <span class="w-7 text-center font-mono text-[10.5px] text-subink">/{{ calcPrefix(turn) }}</span>
                      <button
                        class="grid h-6 w-6 place-items-center rounded-lg border border-line text-muted hover:border-line-strong disabled:opacity-35"
                        :disabled="calcPrefix(turn) >= 30"
                        @click.stop="setCalcPrefix(turn, calcPrefix(turn) + 1)"
                      >
                        <span class="text-[13px] leading-none">+</span>
                      </button>
                    </div>
                  </div>

                  <div class="px-4 py-3">
                    <div v-if="blocksOf(turn).length" class="mb-3 flex items-center gap-1">
                      <div
                        v-for="(b, i) in blocksOf(turn)"
                        :key="i"
                        class="flex h-7 flex-1 items-center justify-center rounded-[5px] font-mono text-[9.5px]"
                        :class="b.active ? 'bg-brand text-canvas' : 'bg-tint text-muted'"
                      >
                        .{{ b.label }}
                      </div>
                    </div>
                    <div class="grid grid-cols-3 gap-2">
                      <div>
                        <div class="text-[9.5px] text-muted">网络地址</div>
                        <div class="mt-0.5 font-mono text-[11px] text-ink">{{ calcOf(turn).network }}</div>
                      </div>
                      <div>
                        <div class="text-[9.5px] text-muted">广播地址</div>
                        <div class="mt-0.5 font-mono text-[11px] text-ink">{{ calcOf(turn).broadcast }}</div>
                      </div>
                      <div>
                        <div class="text-[9.5px] text-muted">可用主机</div>
                        <div class="mt-0.5 font-mono text-[11px] text-ink">{{ calcOf(turn).usable }} 个</div>
                      </div>
                    </div>
                    <p class="mt-3 font-mono text-[10px] text-muted">
                      {{ calcOf(turn).first }} – {{ calcOf(turn).last }} · 块大小 {{ calcOf(turn).block }}
                    </p>
                  </div>
                </div>

                <div
                  v-if="turn.sources.length && turn.status === 'done'"
                  class="mt-3 flex flex-wrap items-center gap-1.5"
                >
                  <span class="flex items-center gap-1 text-[10px] text-muted">
                    <Quote :size="10" />
                    参考原文
                  </span>
                  <button
                    v-for="src in turn.sources.slice(0, 4)"
                    :key="src.id"
                    type="button"
                    class="inline-flex max-w-[220px] items-center gap-1 rounded-full border border-line bg-tint-soft px-2.5 py-0.5 text-[10px] text-subink transition-colors hover:border-brand/40 hover:text-brand"
                    :title="`${src.doc} · ${src.locator}`"
                    @click.stop="locateSource(src)"
                  >
                    <span class="truncate">{{ src.doc }}</span>
                    <span v-if="src.carriedOver" class="shrink-0 text-[9px] text-muted">沿用</span>
                  </button>
                </div>

                <div v-if="turn.answer && turn.status === 'done'" class="mt-3 flex flex-wrap items-center gap-1.5">
                  <button
                    class="pill-btn h-7 border px-2.5 text-[10.5px] disabled:opacity-50"
                    :class="
                      savedRunIds.has(turn.id)
                        ? 'border-success/35 bg-success/8 text-success'
                        : 'border-line bg-surface text-subink hover:border-line-strong'
                    "
                    :disabled="savingRunId === turn.id"
                    @click.stop="saveNote(turn)"
                  >
                    <StickyNote :size="11" />
                    {{ savingRunId === turn.id ? '保存中…' : savedRunIds.has(turn.id) ? '已存笔记' : '存为笔记' }}
                  </button>
                  <button
                    class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink hover:border-line-strong"
                    @click.stop="practiceRelated(turn)"
                  >
                    <PenLine :size="11" />
                    去练相关题
                  </button>
                  <button
                    class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-muted hover:border-line-strong"
                    @click.stop="copyAnswer(turn)"
                  >
                    <Copy :size="11" />
                    复制
                  </button>
                </div>
              </template>
            </div>
          </div>
        </div>
      </div>

      <div class="shrink-0 border-t border-line bg-surface px-3 pb-2.5 pt-2 sm:px-5 sm:py-3">
        <div class="relative mx-auto w-full max-w-[800px]">
          <button
            v-if="userScrolledUp && !draft && activeThread"
            type="button"
            class="pill-btn absolute -top-11 right-0 z-10 h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink shadow-md hover:border-brand/40 hover:text-brand"
            @click="scrollToBottom(true)"
          >
            <ArrowDown :size="11" />
            回到底部
          </button>
          <div
            v-if="refPickerOpen"
            ref="refPickerEl"
            class="absolute bottom-full left-0 z-20 mb-2 w-full max-w-[360px] overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_18px_48px_-18px_rgba(16,24,40,0.28)]"
          >
            <div class="flex items-center gap-2 border-b border-line px-3 py-2">
              <Search :size="13" class="text-muted" />
              <input
                ref="refSearchInputRef"
                v-model="refKeyword"
                type="text"
                placeholder="筛选知识点或课程文档（↑↓ 选择，Enter 插入）"
                class="h-6 min-w-0 flex-1 bg-transparent text-[11.5px] outline-none placeholder:text-muted"
                @keydown="onRefSearchKeydown"
              />
              <button class="icon-btn h-6 w-6" aria-label="关闭引用选择" @click="refPickerOpen = false">
                <X :size="13" />
              </button>
            </div>
            <ul v-if="filteredRefs.length" class="max-h-[220px] overflow-y-auto p-1">
              <li v-for="(opt, idx) in filteredRefs" :key="`${opt.kind}-${opt.id}`">
                <button
                  type="button"
                  class="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-[11.5px] transition-colors"
                  :class="idx === refActiveIndex ? 'bg-tint text-ink' : 'text-subink hover:bg-tint-soft hover:text-ink'"
                  @mouseenter="refActiveIndex = idx"
                  @click="insertRef(opt)"
                >
                  <span class="truncate">{{ opt.label }}</span>
                  <span class="shrink-0 rounded-full bg-tint px-1.5 py-0.5 text-[9.5px] text-muted">
                    {{ opt.kind === 'document' ? '文档' : '知识点' }}
                  </span>
                </button>
              </li>
            </ul>
            <p v-else class="px-3 py-4 text-center text-[11px] text-muted">没有匹配的知识点或文档</p>
          </div>

          <!-- 手机：左栏任务、右栏计划/产物/来源改成可点开的抽屉 -->
          <div class="scroll-x mb-2 flex items-center gap-1.5 overflow-x-auto xl:hidden">
            <button
              class="pill-btn h-7 shrink-0 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink"
              @click="openTasks"
            >
              <ListChecks :size="11" />
              任务 {{ threads.length }}
            </button>
            <button
              class="pill-btn h-7 shrink-0 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink"
              @click="openDetail('plan')"
            >
              计划
            </button>
            <button
              class="pill-btn h-7 shrink-0 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink"
              @click="openDetail('artifact')"
            >
              产物 {{ activeTurn?.artifacts.length ?? 0 }}
            </button>
            <button
              class="pill-btn h-7 shrink-0 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink"
              @click="openDetail('source')"
            >
              来源 {{ activeTurn?.sources.length ?? 0 }}
            </button>
            <span
              v-if="activeThread && activeThread.status === 'waiting_approval'"
              class="shrink-0 rounded-full bg-warn/12 px-2 py-0.5 text-[9.5px] text-warn"
            >
              待审批
            </span>
          </div>

          <div class="flex items-end gap-2 rounded-[16px] border border-line bg-surface px-3 py-2 shadow-[0_2px_10px_-6px_rgba(16,24,40,0.12)] focus-within:border-brand/45 focus-within:ring-2 focus-within:ring-brand/10">
            <button
              class="icon-btn mb-0.5 h-7 w-7"
              :class="refPickerOpen ? 'text-brand' : ''"
              aria-label="引用文档或知识点"
              title="插入知识点或文档名称"
              @click="toggleRefPicker"
            >
              <AtSign :size="14" />
            </button>
            <textarea
              ref="textareaRef"
              v-model="input"
              rows="1"
              :placeholder="draft || !activeThread ? '输入问题，开启新任务' : '继续追问（如：换成 /28 呢？）'"
              class="max-h-[140px] min-h-[28px] min-w-0 flex-1 resize-none bg-transparent py-1 text-[12.5px] leading-relaxed outline-none placeholder:text-muted"
              @input="onTextareaInput"
              @keydown="onTextareaKeydown"
            />
            <button
              v-if="streaming"
              type="button"
              class="mb-0.5 grid h-[28px] w-[28px] shrink-0 place-items-center rounded-full bg-warn text-white transition-all hover:opacity-90 active:scale-95 disabled:opacity-40"
              :disabled="cancelling"
              aria-label="停止生成"
              title="停止生成"
              @click="stopStreaming"
            >
              <Square :size="11" fill="currentColor" />
            </button>
            <button
              v-else
              type="button"
              class="mb-0.5 grid h-[28px] w-[28px] shrink-0 place-items-center rounded-full bg-ink text-canvas transition-all hover:opacity-90 active:scale-95 disabled:opacity-30"
              :disabled="!input.trim()"
              aria-label="发送问题"
              @click="send"
            >
              <ArrowUp :size="13" />
            </button>
          </div>
          <div class="mt-1.5 hidden items-center justify-between text-[10px] text-muted sm:flex">
            <span>Enter 发送 · Shift+Enter 换行 · @ 引用知识点或文档</span>
            <span v-if="!draft && activeThread">当前在「{{ activeThread.title }}」内追问</span>
          </div>
        </div>
      </div>
    </section>

    <aside
      class="flex-col border-line bg-shell"
      :class="
        mobilePanel === 'detail'
          ? 'fixed inset-x-0 bottom-0 z-40 flex max-h-[82vh] flex-col rounded-t-[20px] border-t shadow-[0_-14px_44px_rgba(16,24,40,0.28)]'
          : 'hidden xl:flex xl:w-[320px] xl:shrink-0 xl:border-l'
      "
    >
      <div class="mx-auto mt-2 h-1 w-10 shrink-0 rounded-full bg-line-strong xl:hidden" />
      <div class="flex h-12 shrink-0 items-center gap-0.5 border-b border-line px-2">
        <button
          v-for="t in tabs"
          :key="t.key"
          class="flex flex-1 items-center justify-center gap-1.5 rounded-lg py-1.5 text-[10.5px] transition-colors"
          :class="tab === t.key ? 'bg-surface text-ink shadow-sm' : 'text-muted hover:text-subink'"
          @click="tab = t.key"
        >
          <component :is="t.icon" :size="12" />
          {{ t.label }}
          <span v-if="t.key === 'artifact' && activeTurn" class="text-[9.5px] text-muted">
            {{ activeTurn.artifacts.length }}
          </span>
          <span v-if="t.key === 'source' && activeTurn" class="text-[9.5px] text-muted">
            {{ activeTurn.sources.length }}
          </span>
        </button>
        <button class="icon-btn h-7 w-7 xl:hidden" aria-label="收起详情" @click="mobilePanel = ''">
          <X :size="15" />
        </button>
      </div>

      <div class="min-h-0 flex-1 overflow-y-auto p-3">
        <div v-if="!activeTurn" class="pt-16 text-center text-[11px] text-muted">
          创建任务后，这里会出现计划、产物与来源。
        </div>

        <template v-else>
          <div v-if="tab === 'plan'">
            <div class="mb-2 flex items-center justify-between px-1">
              <span class="text-[10.5px] text-muted">本轮执行计划</span>
              <span class="font-mono text-[10px] text-muted">{{ totalMs }}ms</span>
            </div>
            <ol class="flex flex-col gap-0.5">
              <li
                v-for="p in activeTurn.plan"
                :key="p.id"
                class="flex items-start gap-2.5 rounded-lg px-1.5 py-2"
              >
                <span
                  class="mt-0.5 grid h-4 w-4 shrink-0 place-items-center rounded-full border"
                  :class="
                    p.state === 'done'
                      ? 'border-success/30 bg-success/12 text-success'
                      : p.state === 'active'
                        ? 'border-brand/40 bg-brand-soft text-brand'
                        : 'border-line text-muted'
                  "
                >
                  <Check v-if="p.state === 'done'" :size="10" />
                  <Circle v-else-if="p.state === 'active'" :size="7" class="animate-soft-pulse" />
                </span>
                <span
                  class="text-[11px] leading-[1.5]"
                  :class="p.state === 'todo' ? 'text-muted' : 'text-subink'"
                >
                  {{ p.label }}
                </span>
              </li>
            </ol>
            <div class="mt-2 rounded-xl border border-line bg-tint-soft px-3 py-2.5">
              <div class="flex items-center gap-1.5 text-[10.5px] text-muted">
                <Search :size="11" />
                引用 {{ activeTurn.sources.length }} 个片段 · {{ docCount }} 份文档
              </div>
            </div>
          </div>

          <div v-else-if="tab === 'artifact'" class="flex flex-col gap-2">
            <div v-if="!activeTurn.artifacts.length" class="pt-14 text-center text-[11px] text-muted">
              本轮暂无独立产物；点回答下方的「存为笔记」会归档到这里与「我的」。
            </div>
            <div
              v-for="a in activeTurn.artifacts"
              :key="a.id"
              class="rounded-xl border border-line bg-surface px-3 py-2.5 transition-colors hover:border-line-strong"
            >
              <div class="flex items-start justify-between gap-2">
                <span class="text-[11.5px] font-medium text-ink">{{ a.title }}</span>
                <span class="shrink-0 rounded-full bg-tint px-1.5 py-0.5 text-[9.5px] text-muted">
                  {{ artifactLabel[a.kind] }}
                </span>
              </div>
              <p class="mt-1 text-[10.5px] leading-relaxed text-muted">{{ a.summary }}</p>
              <div class="mt-2 flex items-center gap-2">
                <button
                  class="inline-flex items-center gap-1 text-[10px] text-brand hover:underline"
                  @click="exportArtifact(a)"
                >
                  <Download :size="10" />
                  导出 Markdown
                </button>
                <span class="ml-auto text-[9.5px] text-muted">{{ a.createdAt }}</span>
              </div>
            </div>
          </div>

          <div v-else class="flex flex-col gap-2">
            <div class="mb-1 flex items-center justify-between px-1">
              <span class="text-[10.5px] text-muted">引用原文</span>
              <span class="text-[9.5px] text-muted">点击定位</span>
            </div>
            <div v-if="!activeTurn.sources.length" class="pt-12 text-center text-[11px] text-muted">
              本轮未命中课程文档切片。
            </div>
            <button
              v-for="s in activeTurn.sources"
              :key="s.id"
              :data-source="s.chunkId"
              class="rounded-xl border border-line bg-surface px-3 py-2.5 text-left transition-colors hover:border-brand/35"
              @click="locateSource(s)"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="flex min-w-0 items-center gap-1.5 text-[10.5px] text-subink">
                  <FileText :size="11" class="shrink-0 text-muted" />
                  <span class="truncate">{{ s.doc }}</span>
                </span>
                <span class="shrink-0 font-mono text-[9.5px] text-muted">{{ s.score.toFixed(2) }}</span>
              </div>
              <p class="mt-0.5 flex items-center gap-1.5 text-[9.5px] text-muted">
                <span class="truncate">{{ s.locator }}</span>
                <span
                  v-if="s.carriedOver"
                  class="shrink-0 rounded-full bg-brand/10 px-1.5 py-0.5 text-[9px] text-brand"
                  title="本轮检索未再次命中，沿用上一轮回答的引用"
                >
                  沿用上一轮
                </span>
              </p>
              <p class="mt-1.5 line-clamp-3 text-[10.5px] leading-relaxed text-muted">{{ s.text }}</p>
              <div class="mt-1.5 h-1 overflow-hidden rounded-full bg-tint">
                <div class="h-full rounded-full bg-brand/60" :style="{ width: Math.min(s.score * 100, 100) + '%' }" />
              </div>
            </button>
          </div>
        </template>
      </div>
    </aside>

    <div
      v-if="toast"
      class="pointer-events-none fixed bottom-36 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-3.5 py-1.5 text-[11px] text-canvas shadow-lg lg:bottom-20"
    >
      {{ toast }}
    </div>
  </div>
</template>
