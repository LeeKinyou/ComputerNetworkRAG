<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  ArrowUpRight,
  BarChart3,
  ClipboardList,
  Download,
  Flame,
  MessageSquareText,
  RefreshCw,
  Sparkles,
  Target,
} from 'lucide-vue-next'
import { RouterLink, useRouter } from 'vue-router'
import { api } from '@/api/client'
import type {
  AnalyticsConcept,
  AnalyticsOverview,
  AnalyticsStudent,
  AssignmentList,
  AssignmentRow,
  ErrorTypeStat,
  LearningTrend,
} from '@/api/client'

const router = useRouter()
const range = ref<'week' | 'month'>('week')
const toast = ref('')
const loading = ref(false)
const loadError = ref('')

const stats = ref<AnalyticsOverview | null>(null)
const concepts = ref<AnalyticsConcept[]>([])
const conceptTotal = ref(0)
const conceptCovered = ref(0)
const chapterTitles = ref<Record<string, string>>({})
// 教师端视角切换：'' = 全班，否则只统计某个学生
const scope = ref('')
const students = ref<AnalyticsStudent[]>([])
const trend = ref<LearningTrend | null>(null)
const assignments = ref<AssignmentRow[]>([])
const errorTypes = ref<ErrorTypeStat[]>([])
const wrongDrills = ref(0)

const rangeDays = computed(() => (range.value === 'week' ? 7 : 30))
const rangeLabel = computed(() => (range.value === 'week' ? '近 7 天' : '近 30 天'))

const studentOptions = computed(() =>
  students.value.map((item) => ({
    key: item.user_key,
    name: item.display_name || item.user_key,
    attempts: item.attempts,
    rate: item.rate,
  })),
)

const scopeName = computed(
  () => studentOptions.value.find((item) => item.key === scope.value)?.name ?? '',
)

async function loadOverview() {
  try {
    stats.value = await api.get<AnalyticsOverview>(`/analytics/overview?days=${rangeDays.value}`)
    return true
  } catch {
    stats.value = null
    return false
  }
}

async function loadConcepts() {
  try {
    const params = new URLSearchParams({ days: String(rangeDays.value) })
    if (scope.value) params.set('user_key', scope.value)
    const result = await api.get<{
      items: AnalyticsConcept[]
      total_concepts: number
      covered_concepts: number
    }>(`/analytics/concepts?${params.toString()}`)
    concepts.value = result.items ?? []
    conceptTotal.value = result.total_concepts ?? 0
    conceptCovered.value = result.covered_concepts ?? 0
    return true
  } catch {
    concepts.value = []
    conceptTotal.value = 0
    conceptCovered.value = 0
    return false
  }
}

async function loadTrend() {
  if (!scope.value) {
    trend.value = null
    return
  }
  try {
    trend.value = await api.get<LearningTrend>(
      `/learning/trend?user_key=${scope.value}&days=${range.value === 'week' ? 14 : 30}`,
    )
  } catch {
    trend.value = null
  }
}

async function loadStudents() {
  try {
    const result = await api.get<{ items: AnalyticsStudent[] }>(
      `/analytics/students?days=${rangeDays.value}`,
    )
    students.value = result.items ?? []
  } catch {
    students.value = []
  }
}

async function loadAssignments() {
  try {
    const result = await api.get<AssignmentList>('/assignments')
    assignments.value = result.items ?? []
  } catch {
    assignments.value = []
  }
}

async function loadErrorTypes() {
  try {
    const params = new URLSearchParams({ days: String(rangeDays.value) })
    if (scope.value) params.set('user_key', scope.value)
    const result = await api.get<{ total_drills: number; wrong_drills: number; items: ErrorTypeStat[] }>(
      `/analytics/error-types?${params.toString()}`,
    )
    errorTypes.value = result.items ?? []
    wrongDrills.value = result.wrong_drills ?? 0
  } catch {
    errorTypes.value = []
    wrongDrills.value = 0
  }
}

async function loadChapters() {
  try {
    const result = await api.get<{ items: { id: string; title: string }[] }>(
      '/courses/course_cn/chapters',
    )
    const map: Record<string, string> = {}
    for (const chapter of result.items ?? []) map[chapter.id] = chapter.title
    chapterTitles.value = map
  } catch {
    chapterTitles.value = {}
  }
}

async function loadAll() {
  loading.value = true
  loadError.value = ''
  const [ovOk, conceptsOk] = await Promise.all([
    loadOverview(),
    loadConcepts(),
    loadTrend(),
    loadStudents(),
    loadAssignments(),
    loadErrorTypes(),
    loadChapters(),
  ])
  if (!ovOk && !conceptsOk) {
    loadError.value = '学情数据加载失败，请确认服务正常后重试。'
  }
  loading.value = false
}

async function loadScope() {
  loading.value = true
  await Promise.all([loadConcepts(), loadTrend(), loadErrorTypes()])
  loading.value = false
}

onMounted(loadAll)
watch(range, () => {
  void Promise.all([loadOverview(), loadConcepts(), loadStudents(), loadTrend(), loadErrorTypes()])
})

const scopedPending = computed(
  () => concepts.value.filter((item) => item.state === 'weak' || item.state === 'no_data').length,
)
const weakCount = computed(() => concepts.value.filter((item) => item.state === 'weak').length)
const untriedCount = computed(() => concepts.value.filter((item) => !item.attempts).length)

const scopedPracticeCount = computed(() => {
  if (!trend.value) return 0
  if (range.value === 'week') return trend.value.this_week.attempts
  return trend.value.items.reduce((sum, day) => sum + day.attempts, 0)
})

const scopedPracticeRate = computed(() => {
  if (!trend.value) return 0
  if (range.value === 'week') return trend.value.this_week.rate
  const total = trend.value.items.reduce((sum, day) => sum + day.attempts, 0)
  const correct = trend.value.items.reduce((sum, day) => sum + day.correct, 0)
  return total ? Math.round((correct * 100) / total) : 0
})

const rateDeltaText = computed(() => {
  if (!trend.value || range.value !== 'week') return rangeLabel.value
  const delta = trend.value.rate_delta
  if (!delta) return '与上周持平'
  return delta > 0 ? `较上周 ↑ ${delta} pt` : `较上周 ↓ ${Math.abs(delta)} pt`
})

function conceptTone(state: AnalyticsConcept['state']) {
  if (state === 'weak') return 'bg-[#E8A23C]/80'
  if (state === 'normal') return 'bg-brand/70'
  if (state === 'mastered') return 'bg-success/70'
  return 'bg-tint'
}

const rangeQuestions = computed(() => stats.value?.questions ?? 0)
const modeLine = computed(() => {
  const split = stats.value?.mode_split
  if (!split) return '暂无问答记录'
  return `智能体 ${split.agent} 次 · 快速检索 ${split.rag} 次 · 完成率 ${stats.value?.completion_rate ?? 0}%`
})
const hotQuestion = computed(() => stats.value?.hot_questions?.[0]?.question ?? '')
const hotCount = computed(() => stats.value?.hot_questions?.[0]?.count ?? 0)
const chapterRows = computed(() => stats.value?.chapter_focus ?? [])
const hotList = computed(() =>
  (stats.value?.hot_questions ?? []).map((item) => ({ q: item.question, count: item.count })),
)

/** 真实作业汇总：按已批提交加权计算平均得分率 %，避免不同满分作业直接相加 */
const assignmentSummary = computed(() => {
  const published = assignments.value.filter((row) => row.status === 'published')
  const submitted = assignments.value.reduce((sum, row) => sum + (row.submitted_count ?? 0), 0)
  const ungraded = assignments.value.reduce((sum, row) => sum + (row.ungraded_count ?? 0), 0)
  let weightedScore = 0
  let weightedMax = 0
  for (const row of assignments.value) {
    if (typeof row.avg_score === 'number' && row.graded_count && row.total_score) {
      weightedScore += row.avg_score * row.graded_count
      weightedMax += row.total_score * row.graded_count
    }
  }
  const avgRate = weightedMax > 0 ? Math.round((weightedScore * 100) / weightedMax) : null
  return {
    total: assignments.value.length,
    published: published.length,
    submitted,
    ungraded,
    avgRate,
  }
})

function act(text: string) {
  toast.value = text
  window.setTimeout(() => (toast.value = ''), 2200)
}

/** 薄弱点：按薄弱人数排序，人数相同再看正确率 */
const classWeak = computed(() =>
  concepts.value
    .filter((item) => item.weak_students > 0 || (item.attempts > 0 && item.rate < 60))
    .sort((a, b) => b.weak_students - a.weak_students || a.rate - b.rate),
)

const weakest = computed(() => classWeak.value[0] ?? null)

const teachingSuggestion = computed(() => {
  const parts: string[] = []
  if (weakest.value) {
    if (scope.value) {
      parts.push(
        `${scopeName.value}在「${weakest.value.title}」正确率偏低（${weakest.value.rate}%），建议结合例题重点复讲并安排专项巩固。`,
      )
    } else if (weakest.value.rate < 60) {
      parts.push(
        `全班在「${weakest.value.title}」整体正确率偏低（${weakest.value.rate}%，${weakest.value.weak_students} 人薄弱），建议课上结合例题重点复讲。`,
      )
    } else {
      parts.push(
        `「${weakest.value.title}」全班均分 ${weakest.value.rate}%，但有 ${weakest.value.weak_students} 名同学低于 60%，建议针对性辅导。`,
      )
    }
  }
  if (!scope.value && hotQuestion.value) {
    parts.push(`高频提问集中在「${hotQuestion.value}」（${hotCount.value} 次），可在课上统一梳理。`)
  }
  if (assignmentSummary.value.ungraded > 0) {
    parts.push(`当前有 ${assignmentSummary.value.ungraded} 份作业待批改。`)
  }
  if (!parts.length) {
    return `${rangeLabel.value}暂无明显薄弱点或高频卡点，可按原计划推进下一章节并布置巩固练习。`
  }
  return parts.join('')
})

function generatePaper() {
  const ids = classWeak.value.slice(0, 3).map((item) => item.concept_id)
  if (!ids.length) {
    act('当前时间窗口内没有薄弱知识点')
    return
  }
  void router.push({ path: '/practice', query: { concepts: ids.join(',') } })
}

function askQuestion(question: string) {
  void router.push({
    path: '/chat',
    query: { q: `请整理一份面向课堂讲解的答疑要点：${question}` },
  })
}

function exportCsv() {
  if (!concepts.value.length) {
    act('暂无可导出的概念数据')
    return
  }
  const header = ['知识点', '章节', '作答次数', '答对', '正确率', '覆盖学生', '薄弱学生']
  const rows = concepts.value.map((item) => [
    item.title,
    chapterTitles.value[item.chapter_id ?? ''] ?? '未挂章节',
    item.attempts,
    item.correct,
    `${item.rate}%`,
    item.students,
    item.weak_students,
  ])
  const csv = [header, ...rows]
    .map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(','))
    .join('\r\n')
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  const rangeTag = range.value === 'week' ? '近7天' : '近30天'
  link.download =
    scope.value && scopeName.value
      ? `学情分析-${scopeName.value}-${rangeTag}.csv`
      : `学情分析-概念-${rangeTag}.csv`
  link.click()
  URL.revokeObjectURL(link.href)
  act('已导出概念学情 CSV')
}
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-3 sm:gap-4">
      <div>
        <h1 class="text-[22px] font-semibold leading-tight tracking-[-0.025em] sm:text-[26px]">
          学情分析
          <span v-if="scopeName" class="text-[16px] font-medium text-muted sm:text-[18px]">· {{ scopeName }}</span>
        </h1>
      </div>
      <div class="flex w-full flex-wrap items-center gap-2 sm:w-auto">
        <select
          v-model="scope"
          class="h-9 rounded-full border border-line bg-surface px-3 text-[11px] text-subink outline-none transition-colors hover:border-line-strong"
          @change="loadScope"
        >
          <option value="">全班学生（{{ students.length }} 人有记录）</option>
          <option v-for="s in studentOptions" :key="s.key" :value="s.key">
            {{ s.name }} · {{ s.attempts }} 题
          </option>
        </select>
        <div class="flex items-center gap-0.5 rounded-full bg-tint p-0.5">
          <button
            class="rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
            :class="range === 'week' ? 'bg-surface text-ink shadow-sm' : 'text-muted'"
            @click="range = 'week'"
          >
            近 7 天
          </button>
          <button
            class="rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
            :class="range === 'month' ? 'bg-surface text-ink shadow-sm' : 'text-muted'"
            @click="range = 'month'"
          >
            近 30 天
          </button>
        </div>
        <button
          class="pill-btn h-9 border border-line bg-surface text-[11.5px] text-subink hover:border-line-strong"
          @click="exportCsv"
        >
          <Download :size="13" />
          导出
        </button>
      </div>
    </div>

    <div
      v-if="loadError"
      class="mt-4 flex items-center justify-between gap-3 rounded-2xl border border-warn/35 bg-warn/8 px-4 py-3 text-[11.5px] text-warn"
    >
      <span>{{ loadError }}</span>
      <button
        class="pill-btn h-7 border border-warn/30 bg-surface px-2.5 text-[10.5px] text-subink hover:text-ink"
        @click="loadAll"
      >
        <RefreshCw :size="11" />
        重试
      </button>
    </div>

    <section class="surface mt-4 grid grid-cols-1 divide-line sm:mt-5 md:grid-cols-3 md:divide-x">
      <div class="px-4 py-3.5 sm:px-5 sm:py-4">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <BarChart3 :size="11" />
          {{ scope ? `${scopeName} · ${rangeLabel}练习` : `计算机网络 · ${students.length} 名学生` }}
        </div>
        <div class="mt-2 flex items-end gap-2">
          <span class="text-[28px] font-semibold leading-none tracking-[-0.03em]">
            {{ scope ? scopedPracticeCount : rangeQuestions }}
          </span>
          <span class="mb-0.5 text-[11px] text-muted">
            {{ scope ? `次作答 · ${rangeLabel}` : `次提问 · ${rangeLabel}` }}
          </span>
        </div>
        <p class="mt-2 text-[10px]" :class="scope ? 'text-subink' : 'text-muted'">
          {{ scope ? `正确率 ${scopedPracticeRate}% · ${rateDeltaText}` : modeLine }}
        </p>
      </div>
      <div class="border-t border-line px-4 py-3.5 sm:px-5 sm:py-4 md:border-t-0">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <Flame :size="11" />
          {{ scope ? '待补知识点' : '最热问题' }}
        </div>
        <template v-if="scope">
          <p class="mt-2 text-[12.5px] font-medium text-ink">
            {{ scopedPending }} 个待补
            <span class="text-[10px] font-normal text-muted">/ {{ conceptTotal }} 个知识点</span>
          </p>
          <p class="mt-2 text-[10px] text-muted">
            薄弱 {{ weakCount }} 个 · 未练 {{ untriedCount }} 个
          </p>
        </template>
        <template v-else>
          <p class="mt-2 line-clamp-1 text-[12.5px] font-medium text-ink">
            {{ hotQuestion || '暂无高频提问' }}
          </p>
          <p class="mt-2 text-[10px] text-muted">
            {{ hotQuestion ? `${rangeLabel}被问到 ${hotCount} 次` : `${rangeLabel}还没有课堂问答记录` }}
          </p>
        </template>
      </div>
      <div class="border-t border-line px-4 py-3.5 sm:px-5 sm:py-4 md:border-t-0">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <Target :size="11" />
          最薄弱
        </div>
        <p class="mt-2 text-[12.5px] font-medium text-ink">{{ weakest?.title ?? '暂无薄弱点' }}</p>
        <p class="mt-2 text-[10px]" :class="weakest ? 'text-warn' : 'text-muted'">
          <template v-if="weakest">
            正确率 {{ weakest.rate }}%
            <template v-if="scope"> · 本人</template>
            <template v-else-if="weakest.weak_students"> · {{ weakest.weak_students }} 人薄弱</template>
          </template>
          <template v-else>{{ rangeLabel }}暂无低于 60% 的知识点</template>
        </p>
      </div>
    </section>

    <div class="mt-4 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_328px]">
      <div class="flex flex-col gap-4">
        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <Target :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">章节关注度</h2>
            </div>
            <span class="text-[10px] text-muted">
              {{ scope ? `全班${rangeLabel}提问 · 不随学生切换` : `${rangeLabel}按引用命中统计` }}
            </span>
          </header>
          <div v-if="chapterRows.length && chapterRows.some((c) => c.value > 0)" class="flex flex-col gap-3.5 p-4 sm:p-5">
            <div v-for="c in chapterRows" :key="c.label">
              <div class="flex items-center justify-between text-[11px]">
                <span class="text-subink">{{ c.label }}</span>
                <span class="font-mono text-[10px]" :class="c.value > 0 && c.value < 55 ? 'text-subink' : 'text-muted'">
                  {{ c.value }}%
                </span>
              </div>
              <div class="mt-1.5 h-1.5 overflow-hidden rounded-full bg-tint">
                <div
                  class="h-full rounded-full"
                  :class="c.value >= 40 ? 'bg-brand' : 'bg-brand/55'"
                  :style="{ width: c.value + '%' }"
                />
              </div>
            </div>
          </div>
          <p v-else class="px-5 py-8 text-center text-[11px] text-muted">
            {{ rangeLabel }}暂无带课程引用的提问记录。
          </p>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <BarChart3 :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">概念掌握</h2>
            </div>
            <span class="text-[10px] text-muted">
              {{ rangeLabel }}已覆盖 {{ conceptCovered }} / {{ conceptTotal }} 个知识点
            </span>
          </header>
          <div v-if="concepts.length" class="grid gap-x-7 gap-y-3 p-4 sm:p-5 md:grid-cols-2">
            <div v-for="concept in concepts" :key="concept.concept_id">
              <div class="flex items-center justify-between text-[10.5px]">
                <span class="truncate text-subink">{{ concept.title }}</span>
                <span
                  class="ml-2 shrink-0 font-mono text-[10px]"
                  :class="
                    concept.state === 'weak'
                      ? 'text-warn'
                      : concept.state === 'mastered'
                        ? 'text-success'
                        : 'text-muted'
                  "
                >
                  {{ concept.attempts ? concept.rate + '%' : '未练' }}
                </span>
              </div>
              <div class="mt-1.5 h-[3px] overflow-hidden rounded-full bg-tint">
                <div
                  class="h-full rounded-full"
                  :class="conceptTone(concept.state)"
                  :style="{ width: concept.attempts ? concept.rate + '%' : '0%' }"
                />
              </div>
              <p class="mt-1 text-[9.5px] text-muted">
                {{ concept.attempts }} 次作答 · {{ scope ? '本人' : `${concept.students} 人` }}
                <span v-if="concept.weak_students && !scope" class="text-warn">
                  · {{ concept.weak_students }} 人薄弱
                </span>
              </p>
            </div>
          </div>
          <p v-else class="px-5 py-8 text-center text-[11px] text-muted">
            {{ loading ? '正在加载概念数据…' : `${rangeLabel}还没有作答记录，学生练几题后这里会出现真实分布。` }}
          </p>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <MessageSquareText :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">高频问题</h2>
            </div>
            <span class="text-[10px] text-muted">
              {{ scope ? `全班${rangeLabel}提问 · 不随学生切换` : `${rangeLabel}按提问次数排序` }}
            </span>
          </header>
          <ul v-if="hotList.length" class="p-2">
            <li
              v-for="(q, i) in hotList"
              :key="q.q"
              class="flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl px-3 py-2.5 transition-colors hover:bg-tint-soft"
            >
              <span class="w-4 shrink-0 font-mono text-[10.5px] text-muted">{{ i + 1 }}</span>
              <p class="min-w-0 flex-1 truncate text-[12px] text-subink">{{ q.q }}</p>
              <span class="shrink-0 text-[10.5px] text-muted">{{ q.count }} 次</span>
              <button
                class="inline-flex shrink-0 rounded-full border border-line px-2.5 py-1 text-[10.5px] text-subink transition-colors hover:border-brand/40 hover:text-brand"
                @click="askQuestion(q.q)"
              >
                去问答讲解
              </button>
            </li>
          </ul>
          <p v-else class="px-5 py-8 text-center text-[11px] text-muted">
            {{ rangeLabel }}暂无高频提问记录。
          </p>
        </section>
      </div>

      <div class="flex flex-col gap-4">
        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <div class="flex items-center gap-1.5">
              <Target :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">薄弱点</h2>
            </div>
            <span class="text-[9.5px] text-muted">Top 3</span>
          </header>
          <div class="p-3">
            <div
              v-for="w in classWeak.slice(0, 3)"
              :key="w.concept_id"
              class="mb-2 rounded-xl border border-line bg-tint-soft px-3 py-2.5 last:mb-0"
            >
              <div class="flex items-center justify-between">
                <span class="text-[11px] text-subink">{{ w.title }}</span>
                <span class="font-mono text-[10px]" :class="w.rate < 60 ? 'text-warn' : 'text-muted'">
                  {{ w.rate }}%
                </span>
              </div>
              <p class="mt-1 text-[9.5px] text-muted">
                {{ w.attempts }} 次作答
                <template v-if="!scope"> · {{ w.weak_students }} 人薄弱</template>
              </p>
              <div class="mt-1.5 h-1 overflow-hidden rounded-full bg-tint">
                <div
                  class="h-full rounded-full"
                  :class="w.rate < 60 ? 'bg-warn/80' : 'bg-brand/70'"
                  :style="{ width: w.rate + '%' }"
                />
              </div>
            </div>
            <div v-if="!classWeak.length" class="py-4 text-center text-[10.5px] text-muted">
              {{ rangeLabel }}暂无薄弱知识点
            </div>
            <button
              class="pill-btn mt-1 h-8 w-full justify-center bg-ink text-[10.5px] text-canvas hover:opacity-90 disabled:opacity-40"
              :disabled="!classWeak.length"
              @click="generatePaper"
            >
              <Sparkles :size="12" />
              预览薄弱点专项题
            </button>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <div class="flex items-center gap-1.5">
              <ClipboardList :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">作业批改概览</h2>
            </div>
            <span class="text-[9.5px] text-muted">全班累计 · {{ assignmentSummary.published }} 份进行中</span>
          </header>
          <div class="grid grid-cols-3 divide-x divide-line border-b border-line text-center">
            <div class="px-2 py-3">
              <p class="text-[9.5px] text-muted">累计提交</p>
              <p class="mt-1 text-[16px] font-semibold leading-none">{{ assignmentSummary.submitted }}</p>
            </div>
            <div class="px-2 py-3">
              <p class="text-[9.5px] text-muted">待批改</p>
              <p class="mt-1 text-[16px] font-semibold leading-none" :class="assignmentSummary.ungraded ? 'text-warn' : ''">
                {{ assignmentSummary.ungraded }}
              </p>
            </div>
            <div class="px-2 py-3">
              <p class="text-[9.5px] text-muted">平均得分率</p>
              <p class="mt-1 text-[16px] font-semibold leading-none">
                {{ assignmentSummary.avgRate !== null ? `${assignmentSummary.avgRate}%` : '—' }}
              </p>
            </div>
          </div>
          <div class="p-3">
            <RouterLink
              to="/assignments"
              class="flex w-full items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10.5px] text-subink transition-colors hover:border-line-strong"
            >
              进入作业批改与管理
              <ArrowUpRight :size="11" />
            </RouterLink>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <div class="flex items-center gap-1.5">
              <MessageSquareText :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">子网错因分布</h2>
            </div>
            <span class="text-[9.5px] text-muted">真实诊断 · {{ wrongDrills }} 次</span>
          </header>
          <div v-if="wrongDrills > 0" class="flex flex-col gap-2.5 p-4">
            <div v-for="e in errorTypes" :key="e.key">
              <div class="flex items-center justify-between text-[10px]">
                <span class="text-subink" :title="e.detail">{{ e.label }}</span>
                <span class="font-mono text-muted">{{ e.pct }}%（{{ e.count }}）</span>
              </div>
              <div class="mt-1 h-1 overflow-hidden rounded-full bg-tint">
                <div class="h-full rounded-full bg-brand/60" :style="{ width: e.pct + '%' }" />
              </div>
            </div>
          </div>
          <p v-else class="px-4 py-5 text-center text-[10.5px] leading-relaxed text-muted">
            {{ rangeLabel }}暂无子网计算错题样本。学生在练习中心完成「子网计算训练」后会自动统计真实错因。
          </p>
        </section>

        <section class="surface p-4">
          <div class="flex items-center gap-1.5 text-[10.5px] font-medium text-subink">
            <Sparkles :size="12" class="text-brand" />
            教学建议（基于真实记录）
          </div>
          <p class="mt-2 text-[10.5px] leading-[1.7] text-muted">
            {{ teachingSuggestion }}
          </p>
          <RouterLink
            to="/assignments"
            class="mt-3 flex w-full items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10.5px] text-subink transition-colors hover:border-line-strong"
          >
            去布置针对性作业
            <ArrowUpRight :size="11" />
          </RouterLink>
        </section>
      </div>
    </div>

    <div
      v-if="toast"
      class="pointer-events-none fixed bottom-24 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-3.5 py-1.5 text-[11px] text-canvas shadow-lg lg:bottom-8"
    >
      {{ toast }}
    </div>
  </div>
</template>
