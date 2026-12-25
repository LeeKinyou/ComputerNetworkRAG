<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import {
  ArrowLeft,
  BarChart3,
  ClipboardList,
  MessageSquareText,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  Target,
  Waypoints,
} from 'lucide-vue-next'
import GraphCanvas from '@/components/GraphCanvas.vue'
import { api } from '@/api/client'
import type {
  AnalyticsConcept,
  AnalyticsOverview,
  AssignmentList,
  AssignmentRow,
  ErrorTypeStat,
  GraphDto,
  PendingRun,
} from '@/api/client'
import type { GraphLink, GraphNode } from '@/mock/data'
import type { Mastery } from '@/mock/workbench'

interface HealthInfo {
  status: string
  db_backend?: string
  llm_ready?: boolean
  vision_ready?: boolean
  retriever_ready?: boolean
  embedder?: string
}

const now = ref(new Date())
const loading = ref(false)
const autoRefresh = ref(true)
const lastUpdated = ref('')
const loadError = ref('')

const overview = ref<AnalyticsOverview | null>(null)
const concepts = ref<AnalyticsConcept[]>([])
const conceptCovered = ref(0)
const conceptTotal = ref(0)
const assignments = ref<AssignmentRow[]>([])
const errorTypes = ref<ErrorTypeStat[]>([])
const wrongDrills = ref(0)
const pendingRuns = ref<PendingRun[]>([])
const health = ref<HealthInfo | null>(null)

const graphNodes = ref<GraphNode[]>([])
const graphLinks = ref<GraphLink[]>([])
const graphCategories = ref<{ name: string; color: string }[]>([])
const selectedNodeId = ref('')

let clockTimer: number | undefined
let refreshTimer: number | undefined

const PALETTE = ['#2F6BFF', '#16A34A', '#D97706', '#7C3AED', '#0891B2', '#DB2777', '#64748B']

async function loadAll() {
  loading.value = true
  loadError.value = ''
  const [ovRes, cRes, gRes, asgRes, errRes, hRes, pRes] = await Promise.allSettled([
    api.get<AnalyticsOverview>('/analytics/overview?days=7'),
    api.get<{ items: AnalyticsConcept[]; covered_concepts: number; total_concepts: number }>(
      '/analytics/concepts?days=30',
    ),
    api.get<GraphDto>('/courses/course_cn/graph'),
    api.get<AssignmentList>('/assignments'),
    api.get<{ total_drills: number; wrong_drills: number; items: ErrorTypeStat[] }>(
      '/analytics/error-types?days=30',
    ),
    api.get<HealthInfo>('/health'),
    api.get<{ items: PendingRun[] }>('/runs/pending'),
  ])

  if (ovRes.status === 'fulfilled') overview.value = ovRes.value
  if (cRes.status === 'fulfilled') {
    concepts.value = cRes.value.items ?? []
    conceptCovered.value = cRes.value.covered_concepts ?? 0
    conceptTotal.value = cRes.value.total_concepts ?? 0
  }
  if (asgRes.status === 'fulfilled') assignments.value = asgRes.value.items ?? []
  if (errRes.status === 'fulfilled') {
    errorTypes.value = errRes.value.items ?? []
    wrongDrills.value = errRes.value.wrong_drills ?? 0
  }
  if (hRes.status === 'fulfilled') health.value = hRes.value
  if (pRes.status === 'fulfilled') pendingRuns.value = pRes.value.items ?? []

  if (gRes.status === 'fulfilled') {
    const courseChapters = (gRes.value.chapters ?? []).filter((ch) => ch.kind !== 'document')
    const chapterIndex = new Map<string, number>()
    courseChapters.forEach((ch, idx) => chapterIndex.set(ch.id, idx))
    graphCategories.value = courseChapters.map((ch, idx) => ({
      name: ch.title,
      color: PALETTE[idx % PALETTE.length],
    }))
    const courseNodes = (gRes.value.nodes ?? []).filter((n) => n.source !== 'document')
    const courseIds = new Set(courseNodes.map((n) => n.id))
    graphNodes.value = courseNodes.map((n) => ({
      id: n.id,
      name: n.name,
      category: chapterIndex.get(n.chapter_id ?? '') ?? n.category ?? 0,
      value: Math.max(1, n.question_count ?? 1),
      desc: n.desc ?? '',
      refs: [],
    }))
    graphLinks.value = (gRes.value.links ?? [])
      .filter((l) => courseIds.has(l.source) && courseIds.has(l.target))
      .map((l) => ({ source: l.source, target: l.target, kind: l.kind }))
    if (!selectedNodeId.value || !courseIds.has(selectedNodeId.value)) {
      selectedNodeId.value = weakConcepts.value[0]?.concept_id || graphNodes.value[0]?.id || ''
    }
  }

  if (ovRes.status === 'rejected' && cRes.status === 'rejected') {
    loadError.value = '看板数据加载失败，请确认后端服务运行正常。'
  } else {
    const d = new Date()
    lastUpdated.value = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`
  }
  loading.value = false
}

function setupRefresh() {
  if (refreshTimer) window.clearInterval(refreshTimer)
  if (autoRefresh.value) {
    refreshTimer = window.setInterval(() => void loadAll(), 30000)
  }
}

function toggleAutoRefresh() {
  autoRefresh.value = !autoRefresh.value
  setupRefresh()
}

onMounted(() => {
  void loadAll()
  clockTimer = window.setInterval(() => (now.value = new Date()), 1000)
  setupRefresh()
})
onBeforeUnmount(() => {
  if (clockTimer) window.clearInterval(clockTimer)
  if (refreshTimer) window.clearInterval(refreshTimer)
})

const clock = computed(() =>
  now.value.toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit' }),
)
const seconds = computed(() => String(now.value.getSeconds()).padStart(2, '0'))
const dateText = computed(() =>
  now.value.toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric', weekday: 'long' }),
)

const masteryById = computed<Record<string, Mastery>>(() => {
  const map: Record<string, Mastery> = {}
  for (const item of concepts.value) {
    map[item.concept_id] = item.state === 'no_data' ? 'new' : item.state
  }
  return map
})

const weakConcepts = computed(() =>
  concepts.value
    .filter((item) => item.weak_students > 0 || (item.attempts > 0 && item.rate < 60))
    .sort((a, b) => b.weak_students - a.weak_students || a.rate - b.rate)
    .slice(0, 5),
)

const selectedConceptStat = computed(() => {
  const node = graphNodes.value.find((n) => n.id === selectedNodeId.value)
  const stat = concepts.value.find((c) => c.concept_id === selectedNodeId.value)
  if (!node) return null
  return {
    name: node.name,
    desc: node.desc,
    attempts: stat?.attempts ?? 0,
    rate: stat?.rate ?? 0,
    students: stat?.students ?? 0,
    weakStudents: stat?.weak_students ?? 0,
  }
})

const assignmentStats = computed(() => {
  const published = assignments.value.filter((a) => a.status === 'published').length
  const submitted = assignments.value.reduce((s, a) => s + (a.submitted_count ?? 0), 0)
  const ungraded = assignments.value.reduce((s, a) => s + (a.ungraded_count ?? 0), 0)
  let scoreSum = 0
  let maxSum = 0
  for (const a of assignments.value) {
    if (typeof a.avg_score === 'number' && a.graded_count && a.total_score) {
      scoreSum += a.avg_score * a.graded_count
      maxSum += a.total_score * a.graded_count
    }
  }
  const avgRate = maxSum > 0 ? Math.round((scoreSum * 100) / maxSum) : null
  return { published, submitted, ungraded, avgRate }
})

const coveragePct = computed(() =>
  conceptTotal.value ? Math.round((conceptCovered.value * 100) / conceptTotal.value) : 0,
)
</script>

<template>
  <div class="dark flex h-dvh w-full flex-col overflow-hidden bg-canvas text-ink">
    <header class="flex h-[58px] shrink-0 items-center justify-between gap-2 border-b border-line px-3 sm:h-[62px] sm:px-7">
      <div class="flex min-w-0 items-center gap-2.5 sm:gap-3">
        <div
          class="grid h-8 w-8 shrink-0 place-items-center rounded-[10px] bg-gradient-to-br from-[#3d78ff] to-[#2251d6] text-white shadow-[0_6px_16px_-6px_rgba(47,107,255,0.6)] sm:h-9 sm:w-9"
        >
          <Sparkles :size="16" />
        </div>
        <div class="min-w-0">
          <div class="truncate text-[13.5px] font-semibold tracking-tight sm:text-[14px]">智网系统 · 教师看板</div>
          <div class="mt-0.5 hidden text-[10px] text-muted sm:block">
            计算机网络全班实时学情
            <template v-if="lastUpdated"> · 更新于 {{ lastUpdated }}</template>
          </div>
        </div>
        <span
          class="hidden items-center gap-1.5 rounded-full px-2.5 py-1 text-[10px] md:inline-flex"
          :class="health?.status === 'ok' ? 'bg-success/12 text-success' : 'bg-warn/12 text-warn'"
        >
          <span
            class="h-1.5 w-1.5 rounded-full"
            :class="health?.status === 'ok' ? 'bg-success animate-soft-pulse' : 'bg-warn'"
          />
          {{ health?.status === 'ok' ? '实时数据' : '连接异常' }}
        </span>
      </div>

      <div class="flex shrink-0 items-center gap-2 sm:gap-4">
        <button
          type="button"
          class="hidden h-8 items-center gap-1.5 rounded-full border border-line bg-tint px-2.5 text-[10.5px] text-subink transition-colors hover:border-line-strong hover:text-ink sm:inline-flex"
          @click="toggleAutoRefresh"
        >
          自动刷新：{{ autoRefresh ? '开' : '关' }}
        </button>
        <button
          type="button"
          class="flex h-8 items-center gap-1.5 rounded-full border border-line bg-tint px-2.5 text-[10.5px] text-subink transition-colors hover:border-line-strong hover:text-ink"
          :disabled="loading"
          @click="loadAll"
        >
          <RefreshCw :size="12" :class="loading ? 'animate-spin' : ''" />
          <span class="hidden sm:inline">刷新</span>
        </button>
        <div class="hidden text-right lg:block">
          <div class="font-mono text-[20px] leading-none tracking-tight">
            {{ clock }}<span class="text-[12px] text-muted">:{{ seconds }}</span>
          </div>
          <div class="mt-1 text-[9.5px] text-muted">{{ dateText }}</div>
        </div>
        <RouterLink
          to="/insights"
          class="flex h-8 items-center gap-1.5 rounded-full border border-line bg-tint px-3 text-[11px] text-subink transition-colors hover:border-line-strong hover:text-ink"
        >
          <ArrowLeft :size="12" />
          返回学情
        </RouterLink>
      </div>
    </header>

    <div
      v-if="loadError"
      class="mx-4 mt-3 rounded-xl border border-warn/35 bg-warn/10 px-4 py-2 text-[11.5px] text-warn"
    >
      {{ loadError }}
    </div>

    <main class="grid min-h-0 flex-1 grid-cols-1 content-start gap-3 overflow-y-auto p-3 sm:p-4 lg:grid-cols-[310px_1fr_336px] lg:content-stretch lg:gap-4 lg:overflow-hidden lg:p-5">
      <!-- 左栏：全班关键指标 + 薄弱知识点 + 服务状态 -->
      <div class="flex flex-col gap-3.5 lg:min-h-0">
        <section class="surface grid grid-cols-3 divide-x divide-line">
          <div class="px-3 py-3">
            <div class="text-[9.5px] text-muted">近 7 天提问</div>
            <div class="mt-1 text-[20px] font-semibold leading-none">{{ overview?.questions ?? 0 }}</div>
          </div>
          <div class="px-3 py-3">
            <div class="text-[9.5px] text-muted">完成率</div>
            <div class="mt-1 text-[20px] font-semibold leading-none text-success">
              {{ overview?.completion_rate ?? 0 }}%
            </div>
          </div>
          <div class="px-3 py-3">
            <div class="text-[9.5px] text-muted">概念覆盖</div>
            <div class="mt-1 text-[20px] font-semibold leading-none text-brand">{{ coveragePct }}%</div>
          </div>
        </section>

        <section class="surface flex flex-col overflow-hidden lg:min-h-0 lg:flex-1">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <div class="flex items-center gap-1.5 text-[11.5px] font-medium">
              <Target :size="13" class="text-warn" />
              全班薄弱知识点（近 30 天）
            </div>
            <span class="text-[9.5px] text-muted">{{ weakConcepts.length }} 项</span>
          </header>
          <div class="flex flex-col gap-2 overflow-y-auto p-3 lg:min-h-0 lg:flex-1">
            <button
              v-for="item in weakConcepts"
              :key="item.concept_id"
              type="button"
              class="rounded-xl border px-3 py-2.5 text-left transition-colors"
              :class="
                selectedNodeId === item.concept_id
                  ? 'border-brand/50 bg-brand-soft/40'
                  : 'border-line bg-tint-soft hover:border-line-strong'
              "
              @click="selectedNodeId = item.concept_id"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="truncate text-[11.5px] font-medium text-ink">{{ item.title }}</span>
                <span class="shrink-0 font-mono text-[10.5px] text-warn">{{ item.rate }}%</span>
              </div>
              <div class="mt-1 flex items-center justify-between text-[9.5px] text-muted">
                <span>{{ item.attempts }} 次作答 · {{ item.students }} 人参与</span>
                <span v-if="item.weak_students" class="text-warn">{{ item.weak_students }} 人薄弱</span>
              </div>
              <div class="mt-1.5 h-1 overflow-hidden rounded-full bg-tint">
                <div class="h-full rounded-full bg-warn/80" :style="{ width: `${item.rate}%` }" />
              </div>
            </button>
            <div v-if="!weakConcepts.length" class="py-8 text-center text-[11px] text-muted">
              近 30 天暂无低于 60% 的薄弱知识点
            </div>
          </div>
        </section>

        <section class="surface shrink-0 px-3.5 py-3">
          <div class="flex items-center justify-between text-[10px]">
            <span class="flex items-center gap-1.5" :class="health?.status === 'ok' ? 'text-success' : 'text-warn'">
              <span class="h-1.5 w-1.5 rounded-full" :class="health?.status === 'ok' ? 'bg-success' : 'bg-warn'" />
              {{ health?.status === 'ok' ? '课程服务运行正常' : '服务连接中' }}
            </span>
            <span class="text-muted">知识库 {{ overview?.documents.count ?? 0 }} 份 · {{ overview?.documents.chunks ?? 0 }} 切片</span>
          </div>
          <div class="mt-2 flex flex-wrap justify-between gap-1 text-[9.5px] text-muted">
            <span>智能体 {{ overview?.mode_split.agent ?? 0 }} / 检索 {{ overview?.mode_split.rag ?? 0 }}</span>
            <span>模型：{{ health?.llm_ready ? '已启用' : '模板模式' }}</span>
          </div>
        </section>
      </div>

      <!-- 中栏：真实全班知识图谱掌握分布 -->
      <section class="surface flex min-h-[320px] flex-col overflow-hidden lg:min-h-0">
        <header class="flex items-center justify-between border-b border-line px-4 py-3">
          <div class="flex items-center gap-2">
            <Waypoints :size="14" class="text-muted" />
            <h2 class="text-[12px] font-medium">全班知识掌握图谱</h2>
          </div>
          <div class="flex items-center gap-2 text-[10px] text-muted">
            <span>覆盖 {{ conceptCovered }} / {{ conceptTotal }} 概念</span>
            <RouterLink to="/graph" class="text-brand hover:underline">完整图谱</RouterLink>
          </div>
        </header>
        <div class="min-h-0 flex-1">
          <GraphCanvas
            v-if="graphNodes.length"
            :nodes="graphNodes"
            :links="graphLinks"
            :categories="graphCategories"
            :mastery-map="masteryById"
            :selected-id="selectedNodeId"
            force-dark
            @select="selectedNodeId = $event"
          />
          <div v-else class="grid h-full place-items-center text-[12px] text-muted">
            {{ loading ? '正在加载课程图谱…' : '暂无课程图谱数据' }}
          </div>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-2.5 text-[10.5px]">
          <template v-if="selectedConceptStat">
            <span class="font-medium text-ink">{{ selectedConceptStat.name }}</span>
            <span class="text-muted">
              {{
                selectedConceptStat.attempts
                  ? `全班正确率 ${selectedConceptStat.rate}% · ${selectedConceptStat.attempts} 次作答 · ${selectedConceptStat.weakStudents} 人薄弱`
                  : '全班暂未作答该知识点'
              }}
            </span>
          </template>
          <span v-else class="text-muted">点击图谱节点查看全班掌握统计</span>
        </div>
      </section>

      <!-- 右栏：作业批改 + 子网错因 + 待审批 + 真实高频提问 -->
      <div class="flex flex-col gap-3.5 lg:min-h-0">
        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-3.5 py-2.5">
            <div class="flex items-center gap-1.5">
              <ClipboardList :size="13" class="text-brand" />
              <h2 class="text-[11.5px] font-medium">作业批改状态</h2>
            </div>
            <RouterLink to="/assignments" class="text-[10px] text-brand hover:underline">去批改</RouterLink>
          </header>
          <div class="grid grid-cols-3 divide-x divide-line text-center">
            <div class="px-2 py-3">
              <div class="text-[9.5px] text-muted">已提交</div>
              <div class="mt-1 text-[17px] font-semibold leading-none">{{ assignmentStats.submitted }}</div>
            </div>
            <div class="px-2 py-3">
              <div class="text-[9.5px] text-muted">待批改</div>
              <div class="mt-1 text-[17px] font-semibold leading-none" :class="assignmentStats.ungraded ? 'text-warn' : ''">
                {{ assignmentStats.ungraded }}
              </div>
            </div>
            <div class="px-2 py-3">
              <div class="text-[9.5px] text-muted">平均得分率</div>
              <div class="mt-1 text-[17px] font-semibold leading-none text-brand">
                {{ assignmentStats.avgRate !== null ? `${assignmentStats.avgRate}%` : '—' }}
              </div>
            </div>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-3.5 py-2.5">
            <div class="flex items-center gap-1.5">
              <BarChart3 :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">子网计算错因</h2>
            </div>
            <span class="text-[9.5px] text-muted">近 30 天 · {{ wrongDrills }} 次</span>
          </header>
          <div v-if="wrongDrills > 0" class="space-y-2 p-3">
            <div v-for="e in errorTypes.slice(0, 3)" :key="e.key">
              <div class="flex items-center justify-between text-[10px]">
                <span class="truncate text-subink">{{ e.label }}</span>
                <span class="shrink-0 font-mono text-muted">{{ e.pct }}%（{{ e.count }}）</span>
              </div>
              <div class="mt-1 h-1 overflow-hidden rounded-full bg-tint">
                <div class="h-full rounded-full bg-warn/80" :style="{ width: `${e.pct}%` }" />
              </div>
            </div>
          </div>
          <p v-else class="px-3.5 py-4 text-center text-[10.5px] text-muted">近 30 天暂无子网错因记录</p>
        </section>

        <section v-if="pendingRuns.length" class="surface border-warn/30 px-3.5 py-3">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-1.5 text-[10.5px] font-medium text-warn">
              <ShieldCheck :size="12" />
              待确认审批（{{ pendingRuns.length }}）
            </div>
            <RouterLink to="/chat" class="text-[10px] text-brand hover:underline">去处理</RouterLink>
          </div>
          <p class="mt-1.5 line-clamp-2 text-[10.5px] leading-snug text-subink">
            {{ pendingRuns[0].question }}
          </p>
        </section>

        <section class="surface flex flex-col overflow-hidden lg:min-h-0 lg:flex-1">
          <header class="flex items-center justify-between border-b border-line px-3.5 py-2.5">
            <div class="flex items-center gap-1.5">
              <MessageSquareText :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">近 7 天高频提问</h2>
            </div>
            <span class="text-[9.5px] text-muted">{{ overview?.hot_questions?.length ?? 0 }} 条</span>
          </header>
          <ul v-if="overview?.hot_questions?.length" class="space-y-1 overflow-y-auto p-2 lg:min-h-0 lg:flex-1">
            <li
              v-for="(item, idx) in overview.hot_questions"
              :key="item.question"
              class="flex items-start gap-2 rounded-lg px-2 py-1.5 hover:bg-tint-soft"
            >
              <span class="mt-0.5 w-4 shrink-0 font-mono text-[10px] text-muted">{{ idx + 1 }}</span>
              <p class="line-clamp-2 min-w-0 flex-1 text-[10.5px] leading-snug text-subink">{{ item.question }}</p>
              <span class="shrink-0 font-mono text-[9.5px] text-muted">{{ item.count }} 次</span>
            </li>
          </ul>
          <p v-else class="px-3.5 py-6 text-center text-[10.5px] text-muted">近 7 天暂无高频提问</p>
        </section>
      </div>
    </main>
  </div>
</template>
