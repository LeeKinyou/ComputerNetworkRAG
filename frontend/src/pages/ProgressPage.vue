<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  ArrowRight,
  BookMarked,
  Brain,
  CheckCheck,
  ClipboardList,
  Clock3,
  RefreshCw,
  Sparkles,
  Target,
  TrendingUp,
} from 'lucide-vue-next'
import { RouterLink } from 'vue-router'
import { api } from '@/api/client'
import type {
  AnalyticsConcept,
  LearningPlan,
  LearningTrend,
  PracticeStatsDto,
  WrongBook,
} from '@/api/client'
import { useStudent } from '@/composables/useStudent'

const { currentKey } = useStudent()
const range = ref<'week' | 'month'>('week')
const plan = ref<LearningPlan | null>(null)
const wrongbook = ref<WrongBook | null>(null)
const concepts = ref<AnalyticsConcept[]>([])
const trend = ref<LearningTrend | null>(null)
const trend30 = ref<LearningTrend | null>(null)
const totalStats = ref<PracticeStatsDto | null>(null)
const loadError = ref('')

async function load() {
  const key = currentKey.value
  const uq = key ? `user_key=${key}` : ''
  const uqAmp = uq ? `&${uq}` : ''
  const uqMark = uq ? `?${uq}` : ''
  loadError.value = ''

  const [pRes, wRes, cRes, sRes, t14Res, t30Res] = await Promise.allSettled([
    api.get<LearningPlan>(`/learning/next?limit=3${uqAmp}`),
    api.get<WrongBook>(`/practice/wrongbook${uqMark}`),
    api.get<{ items: AnalyticsConcept[] }>(`/analytics/concepts${uqMark}`),
    api.get<PracticeStatsDto>(`/practice/stats${uqMark}`),
    api.get<LearningTrend>(`/learning/trend?days=14${uqAmp}`),
    api.get<LearningTrend>(`/learning/trend?days=30${uqAmp}`),
  ])

  plan.value = pRes.status === 'fulfilled' ? pRes.value : null
  wrongbook.value = wRes.status === 'fulfilled' ? wRes.value : null
  concepts.value = cRes.status === 'fulfilled' ? cRes.value.items ?? [] : []
  totalStats.value = sRes.status === 'fulfilled' ? sRes.value : null
  trend.value = t14Res.status === 'fulfilled' ? t14Res.value : null
  trend30.value = t30Res.status === 'fulfilled' ? t30Res.value : null

  if (pRes.status === 'rejected' && sRes.status === 'rejected') {
    loadError.value = '学习报告暂时无法加载，请确认服务正常后重试。'
  }
}

onMounted(load)
watch(currentKey, load)

const rangeDays = computed(() => (range.value === 'week' ? 7 : 30))

const totalAttempts = computed(() => totalStats.value?.total ?? 0)

const scopedItems = computed(() => {
  const items = trend30.value?.items ?? []
  return range.value === 'week' ? items.slice(-7) : items
})

const scopedCount = computed(() => scopedItems.value.reduce((sum, day) => sum + day.attempts, 0))
const scopedCorrect = computed(() => scopedItems.value.reduce((sum, day) => sum + day.correct, 0))
const scopedRate = computed(() =>
  scopedCount.value ? Math.round((scopedCorrect.value / scopedCount.value) * 100) : 0,
)
const scopedLabel = computed(() => (range.value === 'week' ? '本周练习' : '本月练习'))

const counts = computed(() => {
  const c = { mastered: 0, weak: 0, new: 0 }
  for (const item of concepts.value) {
    if (item.state === 'mastered') c.mastered += 1
    else if (item.state === 'weak' || item.state === 'normal') c.weak += 1
    else c.new += 1
  }
  return c
})
const total = computed(() => counts.value.mastered + counts.value.weak + counts.value.new)
const pct = (n: number) => (total.value ? Math.round((n / total.value) * 100) : 0)

const masteryRate = computed(() =>
  total.value ? Math.round((counts.value.mastered / total.value) * 100) : 0,
)

const dailySeries = computed(() => {
  const items = trend30.value?.items ?? []
  if (range.value === 'week') {
    return items.slice(-7).map((item) => {
      const [, m, d] = item.date.split('-')
      return { label: `${Number(m)}/${Number(d)}`, value: item.attempts }
    })
  }
  const last28 = items.slice(-28)
  return Array.from({ length: 4 }, (_, i) => {
    const slice = last28.slice(i * 7, (i + 1) * 7)
    return {
      label: `第 ${i + 1} 周`,
      value: slice.reduce((sum, day) => sum + day.attempts, 0),
    }
  })
})

const maxDaily = computed(() => Math.max(...dailySeries.value.map((d) => d.value), 1))
const totalInChart = computed(() => dailySeries.value.reduce((s, d) => s + d.value, 0))

const chapterRows = computed(() => plan.value?.chapters ?? [])

const wrongItems = computed(() => (wrongbook.value?.items ?? []).slice(0, 5))

const weakPoints = computed(() =>
  concepts.value
    .filter((item) => item.state === 'weak')
    .sort((a, b) => a.rate - b.rate)
    .slice(0, 4)
    .map((item) => ({
      id: item.concept_id,
      label: item.title,
      wrong: Math.max(item.attempts - item.correct, 0),
      hint: `${item.attempts} 次作答 · 正确率 ${item.rate}%`,
      rate: item.rate,
    })),
)

const activeDays = computed(() =>
  (trend30.value?.items ?? []).filter((day) => day.attempts > 0).length,
)

const summaryText = computed(() => {
  if (!totalAttempts.value) {
    return '还没有练习记录。先做一组题，这里会自动生成你的学习小结。'
  }
  const weak = weakPoints.value.map((w) => `${w.label}（${w.rate}%）`).join('、')
  const head = `近 ${rangeDays.value} 天完成 ${scopedCount.value} 题，正确率 ${scopedRate.value}%；累计覆盖 ${plan.value?.summary.covered ?? 0}/${plan.value?.summary.total ?? 0} 个知识点。`
  return weak ? `${head} 当前最该补的是 ${weak}。` : `${head} 没有明显薄弱点，可以往没练过的概念推进。`
})

// 14 天正确率折线（SVG 手绘：只有这一天有作答才落点）
const CHART_W = 320
const CHART_H = 96
const trendChart = computed(() => {
  const items = trend.value?.items ?? []
  const padX = 10
  const padTop = 12
  const padBottom = 18
  const stepX = (CHART_W - padX * 2) / Math.max(items.length - 1, 1)
  const yFor = (rate: number) => padTop + (CHART_H - padTop - padBottom) * (1 - rate / 100)
  const dots = items.map((item, index) => ({
    x: padX + index * stepX,
    y: yFor(item.rate),
    rate: item.rate,
    attempts: item.attempts,
  }))
  const active = dots.filter((dot) => dot.attempts > 0)
  if (!active.length) return { line: '', area: '', dots: [] as typeof dots }
  const line = active.map((dot) => `${dot.x.toFixed(1)},${dot.y.toFixed(1)}`).join(' ')
  const area =
    `M ${active[0].x.toFixed(1)} ${CHART_H - padBottom} ` +
    active.map((dot) => `L ${dot.x.toFixed(1)} ${dot.y.toFixed(1)}`).join(' ') +
    ` L ${active[active.length - 1].x.toFixed(1)} ${CHART_H - padBottom} Z`
  return { line, area, dots: active }
})

const hasTrendData = computed(() => (trend.value?.items ?? []).some((item) => item.attempts > 0))
const deltaLabel = computed(() => {
  if (!trend.value) return ''
  const delta = trend.value.rate_delta
  if (!delta) return '与上周持平'
  return delta > 0 ? `↑ ${delta} pt` : `↓ ${Math.abs(delta)} pt`
})
const deltaTone = computed(() => {
  const delta = trend.value?.rate_delta ?? 0
  return delta > 0 ? 'text-success' : delta < 0 ? 'text-warn' : 'text-muted'
})

const firstWeak = computed(() => weakPoints.value[0] ?? null)

const askLink = computed(() => {
  if (!firstWeak.value) return { path: '/chat' }
  return { path: '/chat', query: { q: `帮我系统复习「${firstWeak.value.label}」，先讲原理，再出两道判断题。` } }
})

function retry(conceptId: string | null) {
  return { path: '/practice', query: conceptId ? { concept: conceptId } : {} }
}
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-3 sm:gap-4">
      <div>
        <h1 class="text-[22px] font-semibold leading-tight tracking-[-0.025em] sm:text-[26px]">学习报告</h1>
      </div>
      <div class="flex items-center gap-0.5 rounded-full bg-tint p-0.5">
        <button
          class="rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
          :class="range === 'week' ? 'bg-surface text-ink shadow-sm' : 'text-muted'"
          @click="range = 'week'"
        >
          本周
        </button>
        <button
          class="rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
          :class="range === 'month' ? 'bg-surface text-ink shadow-sm' : 'text-muted'"
          @click="range = 'month'"
        >
          本月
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
        @click="load"
      >
        <RefreshCw :size="11" />
        重试
      </button>
    </div>

    <section class="surface mt-4 grid grid-cols-2 divide-line sm:mt-5 md:grid-cols-4 md:divide-x">
      <div class="px-4 py-3.5 sm:px-5 sm:py-4">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <Clock3 :size="11" />
          {{ scopedLabel }}
        </div>
        <div class="mt-2 flex items-end gap-2">
          <span class="text-[24px] font-semibold leading-none tracking-[-0.02em]">{{ scopedCount }}</span>
          <span class="mb-0.5 flex items-center gap-0.5 text-[9.5px] text-success">
            <TrendingUp :size="10" />
            {{ scopedRate }}% 正确
          </span>
        </div>
      </div>
      <div class="px-4 py-3.5 sm:px-5 sm:py-4">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <CheckCheck :size="11" />
          累计正确率
        </div>
        <div class="mt-2 flex items-end gap-2">
          <span class="text-[24px] font-semibold leading-none tracking-[-0.02em]">
            {{ totalStats?.rate ?? plan?.summary.accuracy ?? 0 }}%
          </span>
          <span class="mb-0.5 text-[9.5px] text-muted">共 {{ totalAttempts }} 次作答</span>
        </div>
      </div>
      <div class="px-4 py-3.5 sm:px-5 sm:py-4">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <BookMarked :size="11" />
          知识点覆盖
        </div>
        <div class="mt-2 flex items-end gap-2">
          <span class="text-[24px] font-semibold leading-none tracking-[-0.02em]">
            {{ plan?.summary.covered ?? 0 }}
          </span>
          <span class="mb-0.5 text-[9.5px] text-muted">/ {{ plan?.summary.total ?? 0 }} 个</span>
        </div>
      </div>
      <div class="px-4 py-3.5 sm:px-5 sm:py-4">
        <div class="flex items-center gap-1.5 text-[10px] text-muted">
          <Target :size="11" />
          掌握度
        </div>
        <div class="mt-2 flex items-end gap-2">
          <span class="text-[24px] font-semibold leading-none tracking-[-0.02em]">{{ masteryRate }}%</span>
          <span class="mb-0.5 text-[9.5px] text-muted">{{ counts.mastered }} / {{ total }} 个</span>
        </div>
      </div>
    </section>

    <div class="mt-4 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_328px]">
      <div class="flex flex-col gap-4">
        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <Brain :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">掌握度</h2>
            </div>
            <RouterLink to="/graph" class="flex items-center gap-0.5 text-[10px] text-muted hover:text-ink">
              去图谱看
              <ArrowRight :size="10" />
            </RouterLink>
          </header>

          <div class="p-4 sm:p-5">
            <div v-if="!total" class="rounded-xl border border-line bg-tint-soft px-4 py-6 text-center">
              <p class="text-[11px] text-muted">还没有可统计的作答记录</p>
              <RouterLink
                to="/practice"
                class="pill-btn mt-3 h-8 bg-ink px-3 text-[10.5px] text-canvas hover:opacity-90"
              >
                去练习中心
                <ArrowRight :size="11" />
              </RouterLink>
            </div>
            <template v-else>
              <div class="flex h-2.5 overflow-hidden rounded-full bg-tint">
                <div class="h-full bg-success/70" :style="{ width: pct(counts.mastered) + '%' }" />
                <div class="h-full bg-warn/75" :style="{ width: pct(counts.weak) + '%' }" />
                <div class="h-full bg-[#9AA6BE]/70" :style="{ width: pct(counts.new) + '%' }" />
              </div>
              <div class="mt-3 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[10px]">
                <span class="flex items-center gap-1.5 text-subink">
                  <span class="h-2 w-2 rounded-full bg-success/70" />
                  已掌握 {{ counts.mastered }} · {{ pct(counts.mastered) }}%
                </span>
                <span class="flex items-center gap-1.5 text-subink">
                  <span class="h-2 w-2 rounded-full bg-warn/75" />
                  薄弱或一般 {{ counts.weak }} · {{ pct(counts.weak) }}%
                </span>
                <span class="flex items-center gap-1.5 text-subink">
                  <span class="h-2 w-2 rounded-full bg-[#9AA6BE]/70" />
                  未练 {{ counts.new }} · {{ pct(counts.new) }}%
                </span>
              </div>

              <div class="mt-5 flex flex-col gap-2.5">
                <div v-for="c in chapterRows" :key="c.chapter_id">
                  <div class="flex items-center justify-between text-[10px]">
                    <span class="text-subink">{{ c.title }}</span>
                    <span class="font-mono" :class="c.rate < 55 ? 'text-warn' : 'text-muted'">
                      {{ c.concepts ? `${c.covered}/${c.concepts} · ${c.rate}%` : '暂无知识点' }}
                    </span>
                  </div>
                  <div class="mt-1 h-1 overflow-hidden rounded-full bg-tint">
                    <div
                      class="h-full rounded-full"
                      :class="c.rate >= 80 ? 'bg-success/70' : c.rate >= 55 ? 'bg-brand/80' : 'bg-warn/75'"
                      :style="{ width: (c.concepts ? c.rate : 0) + '%' }"
                    />
                  </div>
                </div>
              </div>
            </template>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <TrendingUp :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">正确率趋势 · 本周 vs 上周</h2>
            </div>
            <span class="text-[9.5px] text-muted">近 14 天</span>
          </header>
          <div class="px-4 pb-4 pt-4 sm:px-5">
            <div v-if="!hasTrendData" class="py-6 text-center text-[11px] text-muted">
              最近 14 天还没有作答记录，练几题后这里会出现趋势线。
            </div>
            <template v-else>
              <div class="flex items-end justify-between">
                <div>
                  <div class="flex items-baseline gap-1.5">
                    <span class="text-[24px] font-semibold leading-none tracking-[-0.02em]">
                      {{ trend?.this_week.rate ?? 0 }}%
                    </span>
                    <span class="text-[9.5px]" :class="deltaTone">{{ deltaLabel }}</span>
                  </div>
                  <p class="mt-1.5 text-[9.5px] text-muted">
                    本周 {{ trend?.this_week.attempts ?? 0 }} 题 ·
                    {{ trend?.this_week.days ?? 0 }} 天有练习
                  </p>
                </div>
                <p class="text-right text-[9.5px] text-muted">
                  上周 {{ trend?.last_week.rate ?? 0 }}% · {{ trend?.last_week.attempts ?? 0 }} 题
                </p>
              </div>
              <svg viewBox="0 0 320 96" preserveAspectRatio="none" class="mt-2 h-[96px] w-full">
                <path :d="trendChart.area" fill="rgba(37, 99, 235, 0.09)" />
                <polyline
                  :points="trendChart.line"
                  fill="none"
                  stroke="#2563EB"
                  stroke-width="1.6"
                  stroke-linejoin="round"
                  vector-effect="non-scaling-stroke"
                />
                <line
                  v-for="(dot, i) in trendChart.dots"
                  :key="i"
                  :x1="dot.x"
                  :x2="dot.x"
                  :y1="dot.y - 2.5"
                  :y2="dot.y + 2.5"
                  stroke="#2563EB"
                  stroke-width="1.4"
                  vector-effect="non-scaling-stroke"
                />
              </svg>
              <div class="flex items-center justify-between text-[8.5px] text-muted">
                <span>14 天前</span>
                <span>只有当天有作答才落点</span>
                <span>今天</span>
              </div>
            </template>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <TrendingUp :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">{{ range === 'week' ? '近 7 天练习' : '近 4 周练习' }}</h2>
            </div>
            <span class="text-[9.5px] text-muted">共 {{ totalInChart }} 次</span>
          </header>
          <div class="px-4 pb-4 pt-5 sm:px-5">
            <div class="flex h-[96px] items-stretch gap-3">
              <div v-for="d in dailySeries" :key="d.label" class="flex h-full flex-1 flex-col items-center gap-1.5">
                <span class="font-mono text-[8.5px] text-muted">{{ d.value || '' }}</span>
                <div class="flex w-full flex-1 items-end">
                  <div
                    class="w-full rounded-[5px] transition-[height]"
                    :class="d.value === 0 ? 'bg-tint' : 'bg-brand/45'"
                    :style="{ height: Math.max((d.value / maxDaily) * 100, d.value ? 8 : 3) + '%' }"
                  />
                </div>
                <span class="text-[9px] text-muted">{{ d.label }}</span>
              </div>
            </div>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <BookMarked :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">错题本</h2>
              <span class="rounded-md bg-tint px-1.5 py-0.5 text-[9.5px] text-muted">
                {{ wrongbook?.unresolved ?? 0 }}
              </span>
            </div>
            <RouterLink to="/wrongbook" class="flex items-center gap-1 text-[10px] text-muted hover:text-ink">
              <RefreshCw :size="10" />
              全部复习
            </RouterLink>
          </header>
          <ul v-if="wrongItems.length" class="p-2">
            <li
              v-for="m in wrongItems"
              :key="m.question_id"
              class="flex items-center gap-3 rounded-xl px-3 py-2.5 transition-colors hover:bg-tint-soft"
            >
              <span class="w-14 shrink-0 truncate rounded-full bg-tint px-1.5 py-0.5 text-center text-[9px] text-subink">
                {{ m.concept_title }}
              </span>
              <div class="min-w-0 flex-1">
                <p class="truncate text-[11.5px] text-subink">{{ m.stem }}</p>
                <p class="mt-0.5 text-[9.5px] text-muted">
                  错 {{ m.wrong }} 次 / 共 {{ m.attempts }} 次 · {{ m.chapter_title }}
                </p>
              </div>
              <span class="hidden shrink-0 rounded-full bg-warn/12 px-1.5 py-0.5 text-[9px] text-warn sm:inline">待复习</span>
              <RouterLink :to="retry(m.concept_id)" class="shrink-0 text-[9.5px] text-brand hover:underline">
                重练
              </RouterLink>
            </li>
          </ul>
          <div v-else class="px-5 py-8 text-center text-[11px] text-muted">
            目前没有待复习错题。保持住。
          </div>
        </section>
      </div>

      <div class="flex flex-col gap-4">
        <section class="surface p-4">
          <div class="flex items-center gap-1.5 text-[10.5px] font-medium text-subink">
            <Sparkles :size="12" class="text-brand" />
            {{ range === 'week' ? '本周小结' : '本月小结' }}
          </div>
          <p class="mt-2 text-[10.5px] leading-[1.75] text-muted">{{ summaryText }}</p>
          <div class="mt-3 flex flex-col gap-1.5">
            <RouterLink
              :to="askLink"
              class="flex items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10px] text-subink transition-colors hover:border-line-strong"
            >
              {{ firstWeak ? `先复习 ${firstWeak.label}` : '找助教梳理薄弱点' }}
              <ArrowRight :size="10" />
            </RouterLink>
            <RouterLink
              to="/path"
              class="flex items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[10px] text-subink transition-colors hover:border-line-strong"
            >
              调整下周计划
              <ArrowRight :size="10" />
            </RouterLink>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <h2 class="text-[11.5px] font-medium">薄弱点</h2>
            <span class="text-[9px] text-muted">{{ weakPoints.length }} 个</span>
          </header>
          <div class="p-3">
            <div
              v-for="w in weakPoints"
              :key="w.id"
              class="mb-2 rounded-xl border border-line bg-tint-soft px-3 py-2.5 last:mb-0"
            >
              <div class="flex items-center justify-between gap-2">
                <span class="text-[11px] text-subink">{{ w.label }}</span>
                <span class="shrink-0 text-[9px] text-warn">错 {{ w.wrong }} 次</span>
              </div>
              <p class="mt-0.5 text-[9px] text-muted">{{ w.hint }}</p>
            </div>
            <div v-if="!weakPoints.length" class="py-4 text-center text-[10.5px] text-muted">
              暂无低于 60% 的知识点
            </div>
            <RouterLink
              :to="askLink"
              class="pill-btn mt-1 h-8 w-full justify-center bg-ink text-[10.5px] text-canvas hover:opacity-90"
            >
              <Sparkles :size="12" />
              生成针对性复习
            </RouterLink>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3">
            <div class="flex items-center gap-1.5">
              <ClipboardList :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">作业成绩</h2>
            </div>
            <RouterLink to="/assignments" class="text-[10px] text-muted hover:text-ink">全部作业</RouterLink>
          </header>
          <div class="p-4">
            <div v-if="!totalStats?.assignment_summary?.submitted" class="py-2 text-center text-[10.5px] text-muted">
              还没有作业提交记录，批改结果会自动并入掌握度统计。
            </div>
            <div v-else class="grid grid-cols-3 gap-2 text-center">
              <div class="rounded-xl bg-tint-soft px-2 py-2.5">
                <p class="text-[9.5px] text-muted">已提交</p>
                <p class="mt-1 text-[16px] font-semibold leading-none">{{ totalStats.assignment_summary.submitted }}</p>
              </div>
              <div class="rounded-xl bg-tint-soft px-2 py-2.5">
                <p class="text-[9.5px] text-muted">平均得分率</p>
                <p class="mt-1 text-[16px] font-semibold leading-none text-brand">
                  {{ totalStats.assignment_summary.graded ? totalStats.assignment_summary.avg_rate + '%' : '待批' }}
                </p>
              </div>
              <div class="rounded-xl bg-tint-soft px-2 py-2.5">
                <p class="text-[9.5px] text-muted">累计得分</p>
                <p class="mt-1 font-mono text-[13px] font-semibold leading-none">
                  {{ totalStats.assignment_summary.total_score }}/{{ totalStats.assignment_summary.total_max }}
                </p>
              </div>
            </div>
          </div>
        </section>

        <section class="surface p-4">
          <h2 class="text-[11.5px] font-medium">我的记录</h2>
          <div class="mt-3 flex flex-col gap-2.5">
            <div class="flex items-center justify-between gap-2 border-b border-line pb-2.5">
              <span class="text-[10.5px] text-subink">累计作答</span>
              <span class="shrink-0 text-[9px] text-muted">{{ totalAttempts }} 次</span>
            </div>
            <div class="flex items-center justify-between gap-2 border-b border-line pb-2.5">
              <span class="text-[10.5px] text-subink">练过的概念</span>
              <span class="shrink-0 text-[9px] text-muted">{{ plan?.summary.covered ?? 0 }} 个</span>
            </div>
            <div class="flex items-center justify-between gap-2 border-b border-line pb-2.5">
              <span class="text-[10.5px] text-subink">近 30 天活跃</span>
              <span class="shrink-0 text-[9px] text-muted">{{ activeDays }} 天</span>
            </div>
            <div class="flex items-center justify-between gap-2">
              <span class="text-[10.5px] text-subink">待复习错题</span>
              <span class="shrink-0 text-[9px] text-muted">{{ wrongbook?.unresolved ?? 0 }} 题</span>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>
