<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  ArrowRight,
  BookOpen,
  ClipboardList,
  FileText,
  Filter,
  Search,
  Sparkles,
  Waypoints,
  X,
} from 'lucide-vue-next'
import { RouterLink, useRoute } from 'vue-router'
import GraphCanvas from '@/components/GraphCanvas.vue'
import { masteryLabel, type GraphLink, type GraphNode, type Mastery } from '@/types/course'
import {
  api,
  type AnalyticsConcept,
  type GraphChapterDto,
  type GraphDto,
  type PracticeQuestion,
} from '@/api/client'
import { useStudent } from '@/composables/useStudent'

const COURSE_ID = 'course_cn'
const route = useRoute()
const { currentKey } = useStudent()

type NodeKind = 'module' | 'topic' | 'concept'
type SourceRefLink = {
  label: string
  documentId?: string
  chunkId?: string
}
type GraphNodeEx = Omit<GraphNode, 'refs'> & {
  refs: SourceRefLink[]
  chapter_id?: string
  document_id?: string
  document_topic?: string
  group?: string
  source?: string
  node_kind?: NodeKind
  question_count?: number
}
type ChapterStat = { chapter_id: string; label: string; attempts: number; correct: number; rate: number }

const KIND_LABEL: Record<NodeKind, string> = { module: '模块', topic: '主题', concept: '知识点' }
const AI_LABEL: Record<NodeKind, string> = {
  module: '就这个模块问 AI',
  topic: '就这个主题问 AI',
  concept: '针对这个知识点问 AI',
}

const allNodes = ref<GraphNodeEx[]>([])
const allLinks = ref<GraphLink[]>([])
const allChapters = ref<GraphChapterDto[]>([])
const nodeExtra = ref<
  Record<string, { desc?: string; refs: SourceRefLink[]; node_kind?: NodeKind; question_count?: number }>
>({})
const chapterStats = ref<Record<string, ChapterStat>>({})
const conceptMetrics = ref<Record<string, AnalyticsConcept>>({})
const questions = ref<PracticeQuestion[]>([])
const loadError = ref('')
const scope = ref(typeof route.query.scope === 'string' && route.query.scope ? route.query.scope : 'all')
const selectedId = ref<string | null>(
  typeof route.query.focus === 'string' ? route.query.focus : 'tcp',
)
const query = ref('')

const courseChapterOptions = computed(() => allChapters.value.filter((chapter) => chapter.kind !== 'document'))
const docScopes = computed(() => {
  const map = new Map<string, { document_id: string; topic: string; count: number }>()
  for (const chapter of allChapters.value) {
    if (chapter.kind !== 'document' || !chapter.document_id) continue
    if (!map.has(chapter.document_id)) {
      map.set(chapter.document_id, {
        document_id: chapter.document_id,
        topic: chapter.document_topic || chapter.title || '上传文档',
        count: 0,
      })
    }
  }
  for (const node of allNodes.value) {
    if (node.document_id && map.has(node.document_id)) map.get(node.document_id)!.count += 1
  }
  return [...map.values()]
})

/** 按当前「展示范围」过滤节点/连线，并把颜色分类压缩到当前可见范围，避免整页混排。 */
const view = computed(() => {
  const current = scope.value
  let rawChapters = allChapters.value
  let rawNodes = allNodes.value
  if (current === 'course') {
    rawChapters = allChapters.value.filter((chapter) => chapter.kind !== 'document')
    const ids = new Set(rawChapters.map((chapter) => chapter.id))
    rawNodes = allNodes.value.filter((node) => ids.has(node.chapter_id ?? ''))
  } else if (current.startsWith('chapter:')) {
    const chapterId = current.slice('chapter:'.length)
    rawChapters = allChapters.value.filter((chapter) => chapter.id === chapterId)
    rawNodes = allNodes.value.filter((node) => node.chapter_id === chapterId)
  } else if (current.startsWith('doc:')) {
    const documentId = current.slice('doc:'.length)
    rawChapters = allChapters.value.filter(
      (chapter) => chapter.kind === 'document' && chapter.document_id === documentId,
    )
    rawNodes = allNodes.value.filter((node) => node.document_id === documentId)
  }

  const indexById = new Map(rawChapters.map((chapter, index) => [chapter.id, index]))
  const displayTitle = (chapter: GraphChapterDto) => {
    if (chapter.kind !== 'document') return chapter.title
    const group = chapter.group || chapter.title
    if (current.startsWith('doc:')) return group
    const topic = (chapter.document_topic || '').trim()
    const shortTopic = topic.length > 8 ? `${topic.slice(0, 8)}…` : topic
    return shortTopic ? `${shortTopic} · ${group}` : group
  }
  const chapters = rawChapters.map((chapter) => ({ ...chapter, title: displayTitle(chapter) }))
  const nodes = rawNodes.map((node) => {
    const extra = nodeExtra.value[node.id]
    return {
      ...node,
      category: indexById.get(node.chapter_id ?? '') ?? 0,
      desc: extra?.desc ?? node.desc,
      refs: extra?.refs ?? [],
      node_kind: extra?.node_kind ?? node.node_kind ?? 'concept',
      question_count: extra?.question_count ?? node.question_count ?? 0,
    }
  })
  const visibleIds = new Set(nodes.map((node) => node.id))
  const links = allLinks.value.filter((link) => visibleIds.has(link.source) && visibleIds.has(link.target))
  return { nodes, links, chapters }
})

const nodes = computed(() => view.value.nodes)
const links = computed(() => view.value.links)
const chapters = computed(() => view.value.chapters)
const categories = computed(() => chapters.value.map((chapter) => ({ name: chapter.title })))
const selected = computed(() => nodes.value.find((node) => node.id === selectedId.value) ?? null)
const nodeKind = computed<NodeKind>(() => selected.value?.node_kind ?? 'concept')
const kindLabel = computed(() => KIND_LABEL[nodeKind.value])
const isConcept = computed(() => nodeKind.value === 'concept')
const questionCount = computed(() => selected.value?.question_count ?? 0)
const isTrackable = computed(() => isConcept.value && questionCount.value > 0)
const isDocSource = computed(() => Boolean(selected.value?.document_id))
const relatedLabel = computed(() => (isConcept.value ? '相邻知识点' : '相关主题'))
const aiLabel = computed(() => AI_LABEL[nodeKind.value])
const aiPrompt = computed(() => {
  if (!selected.value) return ''
  if (selected.value.document_id) {
    const topic = selected.value.document_topic || '上传文档'
    return `请结合《${topic}》解释「${selected.value.name}」在原文中的含义与作用。`
  }
  if (nodeKind.value === 'concept') return `请讲清楚「${selected.value.name}」，并给一个课程中的例子。`
  return `请解释「${selected.value.name}」在课程知识体系中的含义与作用。`
})
const linkKinds = computed(() => new Set(links.value.map((link) => link.kind)))
const hasPrerequisiteLinks = computed(() => linkKinds.value.has('prerequisite'))
const hasContainsLinks = computed(() => linkKinds.value.has('contains'))
const hasRelatedLinks = computed(() => linkKinds.value.has('related'))

const categoryName = computed(() => {
  if (!selected.value) return ''
  const byChapter = chapters.value.find((chapter) => chapter.id === selected.value?.chapter_id)
  return byChapter?.title ?? categories.value[selected.value.category]?.name ?? ''
})

function masteryOf(node: GraphNodeEx): Mastery {
  const stat = conceptMetrics.value[node.id]
  if (!stat || !stat.attempts || stat.state === 'no_data') return 'new'
  if (stat.state === 'mastered') return 'mastered'
  if (stat.state === 'normal') return 'normal'
  return 'weak'
}

const selectedMetric = computed<AnalyticsConcept | null>(() =>
  selected.value ? conceptMetrics.value[selected.value.id] ?? null : null,
)

const trackableNodes = computed(() =>
  nodes.value.filter((node) => (node.node_kind ?? 'concept') === 'concept' && (node.question_count ?? 0) > 0),
)
const masteryMapReal = computed<Record<string, Mastery>>(() => {
  const map: Record<string, Mastery> = {}
  for (const node of nodes.value) map[node.id] = masteryOf(node)
  return map
})

const mastery = computed<Mastery>(() => (selected.value ? masteryOf(selected.value) : 'new'))

const chapterStat = computed<ChapterStat | null>(() => {
  const chapterId = selected.value?.chapter_id
  return chapterId ? chapterStats.value[chapterId] ?? null : null
})

const counts = computed(() => {
  const counter = { mastered: 0, normal: 0, weak: 0, new: 0 }
  for (const node of trackableNodes.value) counter[masteryOf(node)] += 1
  return counter
})

const masteryTone: Record<string, string> = {
  mastered: 'bg-success/12 text-success',
  normal: 'bg-brand-soft text-brand',
  weak: 'bg-warn/12 text-warn',
  new: 'bg-tint text-muted',
}

const difficultyLabel: Record<string, string> = { easy: '基础', medium: '进阶', hard: '挑战' }

/** 与 GraphCanvas 的章节填充色保持一致（10 组区分色），图例里的色点就是节点底色。 */
const CHAPTER_TONES = [
  '#5B7BD5',
  '#4C9AA8',
  '#7C6BC4',
  '#C08A4E',
  '#5F9E78',
  '#B06A72',
  '#4F83B8',
  '#9A72B8',
  '#7B9A58',
  '#C2765A',
]

const prerequisites = computed(() => {
  if (!selected.value) return []
  return links.value
    .filter((link) => link.kind === 'prerequisite' && link.target === selected.value!.id)
    .flatMap((link) => {
      const found = nodes.value.find((node) => node.id === link.source)
      return found ? [found] : []
    })
})

const nextSteps = computed(() => {
  if (!selected.value) return []
  return links.value
    .filter((link) => link.kind === 'prerequisite' && link.source === selected.value!.id)
    .flatMap((link) => {
      const found = nodes.value.find((node) => node.id === link.target)
      return found ? [found] : []
    })
})

const related = computed(() => {
  if (!selected.value) return []
  const excluded = new Set<string>([
    selected.value.id,
    ...prerequisites.value.map((n) => n.id),
    ...nextSteps.value.map((n) => n.id),
  ])
  const seen = new Set<string>()
  return links.value
    .filter((link) => link.source === selected.value!.id || link.target === selected.value!.id)
    .map((link) => (link.source === selected.value!.id ? link.target : link.source))
    .filter((id) => {
      if (excluded.has(id) || seen.has(id)) return false
      seen.add(id)
      return true
    })
    .slice(0, 6)
    .flatMap((id) => {
      const found = nodes.value.find((node) => node.id === id)
      return found ? [found] : []
    })
})

const practiceLink = computed(() => {
  if (!selected.value || !isTrackable.value) return { path: '/practice', query: {} }
  return {
    path: '/practice',
    query: {
      ...(selected.value.document_id
        ? {}
        : selected.value.chapter_id
          ? { chapter: selected.value.chapter_id }
          : {}),
      concept: selected.value.id,
    },
  }
})

const searchFocused = ref(false)
const searchNotice = ref('')

const searchMatches = computed(() => {
  const kw = query.value.trim().toLowerCase()
  if (!kw) return []
  const currentIds = new Set(nodes.value.map((n) => n.id))
  const scored = allNodes.value
    .filter((node) => {
      const name = node.name.toLowerCase()
      const desc = (node.desc ?? '').toLowerCase()
      return name.includes(kw) || desc.includes(kw)
    })
    .map((node) => ({
      node,
      inScope: currentIds.has(node.id),
      exactName: node.name.toLowerCase().includes(kw),
    }))
  scored.sort((a, b) => Number(b.inScope) - Number(a.inScope) || Number(b.exactName) - Number(a.exactName))
  return scored.slice(0, 8)
})

function pickSearchNode(node: (typeof allNodes.value)[number], inScope: boolean) {
  if (!inScope) scope.value = 'all'
  selectedId.value = node.id
  searchFocused.value = false
  searchNotice.value = ''
}

function search() {
  const keyword = query.value.trim()
  if (!keyword) {
    searchNotice.value = ''
    return
  }
  const first = searchMatches.value[0]
  if (first) {
    pickSearchNode(first.node, first.inScope)
  } else {
    searchNotice.value = `未找到包含「${keyword}」的知识点`
  }
}

function clearSearch() {
  query.value = ''
  searchNotice.value = ''
  searchFocused.value = false
}

function onSearchBlur() {
  window.setTimeout(() => {
    searchFocused.value = false
  }, 150)
}

const weakCursor = ref(0)

function focusWeak() {
  const weakNodes = nodes.value.filter((node) => masteryOf(node) === 'weak')
  if (!weakNodes.length) return
  const idx = weakCursor.value % weakNodes.length
  const hit = weakNodes[idx]
  weakCursor.value = (idx + 1) % weakNodes.length
  selectedId.value = hit.id
}

function applyFocus() {
  const focus = typeof route.query.focus === 'string' ? route.query.focus : ''
  if (!focus || !allNodes.value.some((node) => node.id === focus)) return
  if (!nodes.value.some((node) => node.id === focus)) scope.value = 'all'
  selectedId.value = focus
}

function applyScope() {
  const requested = typeof route.query.scope === 'string' ? route.query.scope : scope.value
  if (!requested || requested === 'all' || requested === 'course') {
    scope.value = requested || 'all'
    return
  }
  if (requested.startsWith('chapter:')) {
    const id = requested.slice('chapter:'.length)
    scope.value = courseChapterOptions.value.some((chapter) => chapter.id === id) ? requested : 'all'
    return
  }
  if (requested.startsWith('doc:')) {
    const docId = requested.slice('doc:'.length)
    scope.value = docScopes.value.some((doc) => doc.document_id === docId) ? requested : 'all'
    return
  }
  scope.value = 'all'
}

watch(() => route.query.focus, applyFocus)
watch(() => route.query.scope, applyScope)

function ensureSelection() {
  const list = nodes.value
  if (selectedId.value && list.some((node) => node.id === selectedId.value)) return
  const best = [...list].sort((a, b) => (b.value ?? 0) - (a.value ?? 0))[0]
  selectedId.value = best?.id ?? null
}

async function loadGraph() {
  loadError.value = ''
  try {
    const graph = await api.get<GraphDto>(`/courses/${COURSE_ID}/graph`)
    allChapters.value = graph.chapters ?? []
    const graphLinks = graph.links ?? []
    allLinks.value = graphLinks.map((link) => ({ ...link }))
    allNodes.value = (graph.nodes ?? []).map((node) => {
      const degree = graphLinks.filter((link) => link.source === node.id || link.target === node.id).length
      return {
        id: node.id,
        name: node.name,
        category: node.category,
        desc: node.desc,
        refs: [],
        value: Math.max(2, degree),
        chapter_id: node.chapter_id ?? undefined,
        document_id: node.document_id,
        document_topic: node.document_topic,
        group: node.group,
        source: node.source,
        node_kind: (node.node_kind ?? 'concept') as NodeKind,
        question_count: node.question_count ?? 0,
      }
    })
    applyScope()
    applyFocus()
    ensureSelection()
  } catch {
    allChapters.value = []
    allNodes.value = []
    allLinks.value = []
    selectedId.value = null
    loadError.value = '知识图谱暂时无法加载，请确认服务正常后重试。'
  }
}

async function loadStats() {
  try {
    const q = currentKey.value ? `?user_key=${currentKey.value}` : ''
    const stats = await api.get<{ by_chapter: ChapterStat[] }>(`/practice/stats${q}`)
    const map: Record<string, ChapterStat> = {}
    for (const row of stats.by_chapter ?? []) map[row.chapter_id] = row
    chapterStats.value = map
  } catch {
    chapterStats.value = {}
  }
}

async function loadMasteryData() {
  try {
    const q = currentKey.value ? `?user_key=${currentKey.value}` : ''
    const res = await api.get<{ items: AnalyticsConcept[] }>(`/analytics/concepts${q}`)
    const map: Record<string, AnalyticsConcept> = {}
    for (const item of res.items ?? []) map[item.concept_id] = item
    conceptMetrics.value = map
  } catch {
    conceptMetrics.value = {}
  }
}

const detailPanelRef = ref<HTMLElement | null>(null)
const detailLoading = ref(false)
let detailSeq = 0
let questionSeq = 0

function onCanvasSelect(id: string) {
  selectedId.value = id
  // 手机与平板端右侧详情折在下方，点击节点后平滑滚到详情面板提供直观反馈
  if (typeof window !== 'undefined' && window.innerWidth < 1280) {
    window.setTimeout(() => {
      detailPanelRef.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }, 60)
  }
}

async function loadDetail() {
  const targetId = selectedId.value
  if (!targetId) return
  const node = allNodes.value.find((item) => item.id === targetId)
  if (!node) return
  const seq = ++detailSeq
  detailLoading.value = true
  try {
    const detail = await api.get<{
      title: string
      description: string
      node_kind?: NodeKind
      question_count?: number
      sources: {
        document_id?: string
        chunk_id?: string
        title: string
        locator?: { section_path?: string[]; page?: number | null }
      }[]
    }>(`/concepts/${targetId}`)
    if (seq !== detailSeq || selectedId.value !== targetId) return
    const refs: SourceRefLink[] = (detail.sources ?? []).map((source) => {
      const path = (source.locator?.section_path ?? []).join(' / ')
      const page = source.locator?.page ? `第 ${source.locator.page} 页` : ''
      return {
        label: [source.title, path || page].filter(Boolean).join(' · '),
        documentId: source.document_id,
        chunkId: source.chunk_id,
      }
    })
    nodeExtra.value = {
      ...nodeExtra.value,
      [targetId]: {
        desc: detail.description || node.desc,
        refs,
        ...(detail.node_kind ? { node_kind: detail.node_kind } : {}),
        ...(typeof detail.question_count === 'number' ? { question_count: detail.question_count } : {}),
      },
    }
  } catch {
    // 详情拉取失败时保留图谱自带描述
  } finally {
    if (seq === detailSeq) detailLoading.value = false
  }
}

async function loadQuestions() {
  const targetId = selectedId.value
  const node = allNodes.value.find((item) => item.id === targetId)
  const kind = node?.node_kind ?? 'concept'
  const seq = ++questionSeq
  if (!targetId || kind !== 'concept' || (node?.question_count ?? 0) <= 0) {
    questions.value = []
    return
  }
  try {
    const result = await api.get<{ items: PracticeQuestion[] }>(
      `/questions?limit=5&shuffle=false&concept_id=${targetId}`,
    )
    if (seq !== questionSeq || selectedId.value !== targetId) return
    questions.value = result.items
  } catch {
    if (seq === questionSeq) questions.value = []
  }
}

watch(selectedId, () => {
  void loadDetail()
  void loadQuestions()
})

watch(scope, () => {
  ensureSelection()
})

onMounted(() => {
  void loadGraph().then(() => {
    void loadDetail()
    void loadStats()
    void loadMasteryData()
    void loadQuestions()
  })
})

watch(currentKey, () => {
  void loadMasteryData()
  void loadStats()
})
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-3 sm:gap-4">
      <div>
        <h1 class="text-[22px] font-semibold leading-tight tracking-[-0.025em] sm:text-[26px]">知识图谱</h1>
      </div>
      <div class="relative w-full sm:w-auto">
        <Search :size="14" class="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted" />
        <input
          v-model="query"
          type="text"
          placeholder="搜索知识点或主题（如 tcp / cidr）"
          class="h-9 w-full rounded-full border border-line bg-surface pl-9 pr-8 text-[12.5px] text-ink outline-none transition-colors placeholder:text-muted focus:border-brand/50 focus:ring-2 focus:ring-brand/10 sm:w-[272px]"
          @focus="searchFocused = true"
          @blur="onSearchBlur"
          @input="searchNotice = ''"
          @keydown.enter="search"
          @keydown.escape="clearSearch"
        />
        <button
          v-if="query"
          type="button"
          aria-label="清空搜索"
          class="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
          @mousedown.prevent="clearSearch"
        >
          <X :size="13" />
        </button>

        <div
          v-if="searchFocused && query.trim()"
          class="absolute right-0 top-11 z-30 w-full overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_16px_40px_-16px_rgba(16,24,40,0.3)] sm:w-[300px]"
        >
          <ul v-if="searchMatches.length" class="max-h-[260px] overflow-y-auto p-1.5">
            <li v-for="match in searchMatches" :key="match.node.id">
              <button
                type="button"
                class="flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2 text-left transition-colors hover:bg-tint"
                @mousedown.prevent="pickSearchNode(match.node, match.inScope)"
              >
                <div class="min-w-0">
                  <p class="truncate text-[12px] font-medium text-ink">{{ match.node.name }}</p>
                  <p v-if="match.node.desc" class="truncate text-[10px] text-muted">{{ match.node.desc }}</p>
                </div>
                <span
                  v-if="!match.inScope"
                  class="shrink-0 rounded-full bg-tint-soft px-2 py-0.5 text-[9.5px] text-muted"
                >
                  切到全部
                </span>
              </button>
            </li>
          </ul>
          <p v-else class="px-3.5 py-3 text-[11px] text-muted">
            没有匹配「{{ query.trim() }}」的知识点，换个关键词试试
          </p>
        </div>
        <p v-else-if="searchNotice" class="mt-1 text-right text-[10.5px] text-warn">
          {{ searchNotice }}
        </p>
      </div>
    </div>

    <div class="mt-4 flex flex-wrap items-center gap-2.5">
      <span class="inline-flex items-center gap-1.5 text-[10.5px] text-muted">
        <Filter :size="12" />
        展示范围
      </span>
      <select
        v-model="scope"
        class="h-8 rounded-full border border-line bg-surface px-3 text-[11px] text-subink outline-none transition-colors focus:border-brand/50 focus:ring-2 focus:ring-brand/10"
      >
        <option value="all">全部（课程 + 上传文档）</option>
        <option value="course">课程核心（全部章节）</option>
        <optgroup v-if="courseChapterOptions.length" label="按课程章节">
          <option v-for="chapter in courseChapterOptions" :key="chapter.id" :value="`chapter:${chapter.id}`">
            {{ chapter.title }}
          </option>
        </optgroup>
        <optgroup v-if="docScopes.length" label="按上传文档">
          <option v-for="doc in docScopes" :key="doc.document_id" :value="`doc:${doc.document_id}`">
            《{{ doc.topic }}》（{{ doc.count }} 个知识点）
          </option>
        </optgroup>
      </select>
      <span class="text-[10px] text-muted">只渲染所选范围，其他内容不参与成图；颜色代表所属模块，节点角色由内容自动识别</span>
    </div>

    <div class="mt-4 flex flex-wrap items-center gap-x-2 gap-y-2">
      <template v-if="trackableNodes.length">
        <span class="hidden text-[10px] text-muted sm:inline">描边</span>
        <span class="flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-[10.5px] text-subink">
          <span class="h-2.5 w-2.5 rounded-full border-2 border-[#1E7A55]" />
          已掌握 {{ counts.mastered }}
        </span>
        <span class="flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-[10.5px] text-subink">
          <span class="h-2.5 w-2.5 rounded-full border-2 border-[#3B71E8]" />
          一般 {{ counts.normal }}
        </span>
        <button
          class="flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-[10.5px] text-subink transition-colors hover:border-warn/40"
          @click="focusWeak"
        >
          <span class="h-2.5 w-2.5 rounded-full border-2 border-[#E2622B]" />
          薄弱 {{ counts.weak }}
        </button>
        <span class="flex items-center gap-1.5 rounded-full border border-line bg-surface px-2.5 py-1 text-[10.5px] text-subink">
          <span class="h-2.5 w-2.5 rounded-full border-2 border-[#B9C3D4]" />
          未学 {{ counts.new }}
        </span>

        <span class="mx-0.5 hidden h-3.5 w-px bg-line sm:block" />
      </template>

      <span class="hidden text-[10px] text-muted sm:inline">填充</span>
      <span
        v-for="(chapter, index) in chapters"
        :key="chapter.id"
        class="hidden items-center gap-1.5 text-[10px] text-muted sm:flex"
      >
        <span
          class="h-1.5 w-1.5 rounded-full"
          :style="{ backgroundColor: CHAPTER_TONES[index % CHAPTER_TONES.length] }"
        />
        {{ chapter.title }}
      </span>
      <span v-if="chapters.length" class="text-[10px] text-muted sm:hidden">
        共 {{ chapters.length }} 个分组 · 点节点看详情
      </span>

      <span class="ml-auto text-[10px] text-muted">
        {{ nodes.length }} 个节点 · {{ links.length }} 条关系
      </span>
    </div>

    <div class="mt-4 grid grid-cols-[minmax(0,1fr)] gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
      <section class="surface relative overflow-hidden">
        <div
          class="pointer-events-none absolute inset-0 bg-[radial-gradient(90%_55%_at_50%_0%,rgba(92,134,230,0.055),transparent_70%)]"
        />
        <div class="relative h-[420px] w-full sm:h-[500px] xl:h-[600px]">
          <div v-if="loadError" class="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
            <p class="text-[12.5px] text-muted">{{ loadError }}</p>
            <button
              class="pill-btn h-8 border border-line bg-surface px-3.5 text-[11px] text-subink hover:border-line-strong hover:text-ink"
              @click="loadGraph().then(() => { loadDetail(); loadStats(); loadMasteryData(); loadQuestions(); })"
            >
              重试
            </button>
          </div>
          <div v-else class="h-full w-full">
            <GraphCanvas
              :nodes="nodes"
              :links="links"
              :categories="categories"
              :mastery="masteryMapReal"
              :selected-id="selectedId"
              @select="onCanvasSelect"
            />
          </div>
        </div>

        <div
          v-if="links.length"
          class="pointer-events-none absolute bottom-3 left-3 flex max-w-[calc(100%-1.5rem)] flex-wrap items-center gap-2.5 rounded-full border border-line bg-surface/85 px-3 py-1.5 text-[9.5px] text-muted shadow-[0_8px_24px_-16px_rgba(16,24,40,0.22)] backdrop-blur-xl sm:bottom-4 sm:left-4 sm:gap-3 sm:px-3.5 sm:text-[10px]"
        >
          <span v-if="hasPrerequisiteLinks" class="flex items-center gap-1.5">
            <span class="relative h-[2px] w-5 rounded-full bg-[#5C86E6]">
              <span class="absolute -right-1 -top-[3px] h-0 w-0 border-y-[4px] border-l-[5px] border-y-transparent border-l-[#5C86E6]" />
            </span>
            先修
          </span>
          <span v-if="hasContainsLinks" class="flex items-center gap-1.5">
            <span class="h-px w-5 border-t-[1.5px] border-dashed border-[#C3CAD8]" />包含
          </span>
          <span v-if="hasRelatedLinks" class="flex items-center gap-1.5">
            <span class="h-px w-5 border-t border-[#C9D0DD]" />关联
          </span>
        </div>
      </section>

      <section ref="detailPanelRef" class="surface flex flex-col overflow-hidden xl:min-h-[600px]">
        <header class="flex items-center justify-between border-b border-line px-4 py-3">
          <div class="flex items-center gap-2">
            <Waypoints :size="14" class="text-muted" />
            <h2 class="text-[12px] font-medium">{{ selected ? kindLabel : '节点详情' }}</h2>
          </div>
          <span
            v-if="selected && (nodeKind !== 'concept' || !isTrackable)"
            class="rounded-full bg-tint px-2 py-0.5 text-[9.5px] text-muted"
          >
            {{ kindLabel }}
          </span>
          <span
            v-else-if="selected"
            class="rounded-full px-2 py-0.5 text-[9.5px]"
            :class="masteryTone[mastery]"
          >
            {{ masteryLabel[mastery] }}
          </span>
        </header>

        <div v-if="selected" class="flex min-h-0 flex-1 flex-col">
          <div class="border-b border-line p-4">
            <span class="text-[10px] text-muted">{{ categoryName }}</span>
            <h3 class="mt-1 text-[19px] font-semibold tracking-tight">{{ selected.name }}</h3>
            <p class="mt-2 text-[12px] leading-relaxed text-subink">{{ selected.desc }}</p>

            <div
              v-if="isDocSource && nodeKind !== 'concept'"
              class="mt-3 flex items-center gap-1.5 rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10.5px] text-subink"
            >
              <FileText :size="11" class="shrink-0 text-muted" />
              来自上传文档{{ selected.document_topic ? `《${selected.document_topic}》` : '' }} · 仅用于查看资料结构
            </div>
            <div
              v-else-if="isTrackable && (selectedMetric?.attempts || chapterStat)"
              class="mt-3 flex items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10.5px] text-subink"
            >
              <span class="flex items-center gap-1.5">
                <Sparkles
                  :size="11"
                  :class="
                    (selectedMetric?.attempts ? selectedMetric.rate : chapterStat?.rate ?? 0) >= 80
                      ? 'text-success'
                      : 'text-warn'
                  "
                />
                <template v-if="selectedMetric?.attempts">
                  本知识点已答 {{ selectedMetric.attempts }} 题 · 正确率 {{ selectedMetric.rate }}%
                </template>
                <template v-else-if="chapterStat">
                  本章已答 {{ chapterStat.attempts }} 题 · 正确率 {{ chapterStat.rate }}%
                </template>
              </span>
              <RouterLink :to="practiceLink" class="text-brand hover:underline">去练</RouterLink>
            </div>
            <div v-else-if="isTrackable" class="mt-3 text-[10px] text-muted">
              本章还没做过题，可以先看原文，再去做一组练习。
              <RouterLink :to="practiceLink" class="ml-1 text-brand hover:underline">去练</RouterLink>
            </div>
            <div
              v-else-if="isDocSource"
              class="mt-3 flex items-center gap-1.5 rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10.5px] text-subink"
            >
              <FileText :size="11" class="shrink-0 text-muted" />
              来自上传文档{{ selected.document_topic ? `《${selected.document_topic}》` : '' }} · 暂未关联题目
            </div>
          </div>

          <div class="min-h-0 flex-1 overflow-y-auto p-4">
            <div class="flex items-center justify-between text-[10.5px] text-muted">
              <span>原文出处</span>
              <span v-if="detailLoading" class="text-[10px] text-brand">加载中…</span>
            </div>
            <ul class="mt-2 flex flex-col gap-1.5">
              <li v-for="(ref, idx) in selected.refs" :key="`${ref.chunkId ?? ref.label}-${idx}`">
                <RouterLink
                  v-if="ref.documentId"
                  :to="{
                    path: '/documents',
                    query: { doc: ref.documentId, ...(ref.chunkId ? { chunk: ref.chunkId } : {}) },
                  }"
                  class="flex items-center gap-2 rounded-xl border border-line bg-tint-soft px-3 py-2.5 text-[11px] text-subink transition-colors hover:border-brand/35 hover:text-ink"
                >
                  <FileText :size="12" class="shrink-0 text-muted" />
                  <span class="min-w-0 flex-1 truncate">{{ ref.label }}</span>
                  <ArrowRight :size="11" class="shrink-0 text-muted" />
                </RouterLink>
                <div
                  v-else
                  class="flex items-center gap-2 rounded-xl border border-line bg-tint-soft px-3 py-2.5 text-[11px] text-subink"
                >
                  <FileText :size="12" class="shrink-0 text-muted" />
                  <span class="min-w-0 flex-1 truncate">{{ ref.label }}</span>
                </div>
              </li>
              <li v-if="!selected.refs.length && !detailLoading" class="text-[10.5px] text-muted">
                {{ isDocSource ? '上传文档里暂未定位到对应原文段落。' : '暂无原文出处记录。' }}
              </li>
            </ul>

            <template v-if="prerequisites.length">
              <div class="mt-4 text-[10.5px] text-muted">前置知识</div>
              <div class="mt-2 flex flex-wrap gap-1.5">
                <button
                  v-for="pre in prerequisites"
                  :key="pre.id"
                  class="rounded-full border border-line bg-tint-soft px-2.5 py-1 text-[10.5px] text-subink transition-colors hover:border-brand/40 hover:text-ink"
                  @click="selectedId = pre.id"
                >
                  {{ pre.name }}
                </button>
              </div>
            </template>

            <template v-if="nextSteps.length">
              <div class="mt-4 text-[10.5px] text-muted">下一步</div>
              <div class="mt-2 flex flex-wrap gap-1.5">
                <button
                  v-for="step in nextSteps"
                  :key="step.id"
                  class="flex items-center gap-1 rounded-full border border-[#4C7DF0]/30 bg-[#4C7DF0]/8 px-2.5 py-1 text-[10.5px] text-[#3A6BE0] transition-colors hover:border-[#4C7DF0]/50"
                  @click="selectedId = step.id"
                >
                  {{ step.name }}
                  <ArrowRight :size="10" />
                </button>
              </div>
            </template>

            <template v-if="related.length">
              <div class="mt-4 text-[10.5px] text-muted">{{ relatedLabel }}</div>
              <div class="mt-2 flex flex-wrap gap-1.5">
                <button
                  v-for="n in related"
                  :key="n.id"
                  class="rounded-full border border-line bg-tint-soft px-2.5 py-1 text-[10.5px] text-subink transition-colors hover:border-brand/30 hover:bg-brand-soft/60 hover:text-ink"
                  @click="selectedId = n.id"
                >
                  {{ n.name }}
                </button>
              </div>
            </template>

            <template v-if="isConcept">
              <div class="mt-4 flex items-center justify-between">
                <span class="text-[10.5px] text-muted">相关题目</span>
                <span v-if="questionCount > 0" class="text-[9px] text-muted">{{ questions.length }} 道</span>
              </div>
              <div class="mt-2 flex flex-col gap-1.5">
                <RouterLink
                  v-for="question in questions"
                  :key="question.id"
                  :to="practiceLink"
                  class="flex items-center gap-2 rounded-xl border border-line px-3 py-2.5 text-left transition-colors hover:border-line-strong hover:bg-tint-soft"
                >
                  <ClipboardList :size="12" class="shrink-0 text-muted" />
                  <span class="min-w-0 flex-1 truncate text-[10.5px] text-subink">{{ question.stem }}</span>
                  <span class="shrink-0 rounded bg-tint px-1.5 py-0.5 text-[9px] text-muted">
                    {{ difficultyLabel[question.difficulty] ?? '进阶' }}
                  </span>
                  <ArrowRight :size="11" class="shrink-0 text-muted" />
                </RouterLink>
                <div v-if="!questions.length" class="rounded-xl border border-dashed border-line px-3 py-3 text-[10px] text-muted">
                  暂无配题，可以先看原文，或直接问 AI。
                </div>
              </div>
            </template>
          </div>

          <div class="flex flex-col gap-2 border-t border-line p-3">
            <RouterLink
              v-if="isConcept"
              :to="{
                path: `/learn/${selected.id}`,
                query: {
                  from: 'graph',
                  ...(selected.document_id ? { scope: `doc:${selected.document_id}` } : scope !== 'all' ? { scope } : {}),
                },
              }"
              class="pill-btn h-9 w-full justify-center border border-line bg-surface text-[11.5px] text-subink hover:border-brand/40 hover:text-brand"
            >
              <BookOpen :size="13" />
              进入概念导学
            </RouterLink>
            <RouterLink
              :to="{ path: '/chat', query: { q: aiPrompt } }"
              class="pill-btn h-9 w-full justify-center bg-ink text-[11.5px] text-canvas hover:opacity-90"
            >
              <Sparkles :size="13" />
              {{ aiLabel }}
            </RouterLink>
          </div>
        </div>

        <div v-else class="flex flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
          <Waypoints :size="22" class="text-line-strong" />
          <p class="text-[12px] text-muted">点击图中节点查看详情</p>
        </div>
      </section>
    </div>
  </div>
</template>
