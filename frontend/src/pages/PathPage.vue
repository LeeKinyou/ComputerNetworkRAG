<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ListChecks, RefreshCw, RotateCcw, SlidersHorizontal, Sparkles, Target, TrendingUp, X } from 'lucide-vue-next'
import { api } from '@/api/client'
import type { AnalyticsConcept, LearningPlan, PlanPreferences } from '@/api/client'
import PlanTaskItem from '@/components/PlanTaskItem.vue'
import { useAuth } from '@/composables/useAuth'
import { useStudent } from '@/composables/useStudent'

const { currentKey, current } = useStudent()
const { isTeacherAccount } = useAuth()
const plan = ref<LearningPlan | null>(null)
const conceptTitles = ref<Record<string, string>>({})
const loading = ref(false)
const loadError = ref('')
const savingPref = ref(false)
const prefError = ref('')
const dailyMinutes = ref(45)
const focusChapterId = ref('')
const skippedConcepts = ref<string[]>([])
const MINUTE_PRESETS = [15, 30, 45, 60, 90]

async function ensureConceptTitles() {
  if (Object.keys(conceptTitles.value).length) return
  try {
    const res = await api.get<{ items: AnalyticsConcept[] }>('/analytics/concepts?course_id=course_cn')
    const map: Record<string, string> = {}
    for (const item of res.items ?? []) map[item.concept_id] = item.title
    conceptTitles.value = map
  } catch {
    // 名称拉取失败时退回展示 concept_id
  }
}

let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  loading.value = true
  loadError.value = ''
  try {
    const q = currentKey.value ? `?user_key=${encodeURIComponent(currentKey.value)}` : ''
    const data = await api.get<LearningPlan>(`/learning/next${q}`)
    if (seq !== requestSeq) return
    plan.value = data
    if (data.preferences) {
      dailyMinutes.value = data.preferences.daily_minutes ?? 45
      focusChapterId.value = data.preferences.focus_chapter_id ?? ''
      skippedConcepts.value = [...(data.preferences.skipped_concepts ?? [])]
      if (skippedConcepts.value.length) void ensureConceptTitles()
    }
  } catch {
    if (seq !== requestSeq) return
    plan.value = null
    loadError.value = '学习计划加载失败，请确认服务正常后重试。'
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

async function savePreferences(nextMinutes: number, nextFocus: string, nextSkipped: string[]) {
  if (isTeacherAccount.value) return
  savingPref.value = true
  prefError.value = ''
  try {
    await api.put<PlanPreferences>('/learning/preferences', {
      user_key: currentKey.value || undefined,
      daily_minutes: nextMinutes,
      focus_chapter_id: nextFocus || null,
      skipped_concepts: nextSkipped,
    })
    dailyMinutes.value = nextMinutes
    focusChapterId.value = nextFocus
    skippedConcepts.value = [...nextSkipped]
    await load()
  } catch {
    prefError.value = '保存计划偏好失败，请稍后重试。'
  } finally {
    savingPref.value = false
  }
}

function setDailyMinutes(minutes: number) {
  if (savingPref.value || minutes === dailyMinutes.value) return
  void savePreferences(minutes, focusChapterId.value, skippedConcepts.value)
}

function onFocusChapterChange(event: Event) {
  const nextFocus = (event.target as HTMLSelectElement).value
  void savePreferences(dailyMinutes.value, nextFocus, skippedConcepts.value)
}

function skipConcept(conceptId: string) {
  if (savingPref.value || skippedConcepts.value.includes(conceptId)) return
  void savePreferences(dailyMinutes.value, focusChapterId.value, [...skippedConcepts.value, conceptId])
}

function restoreSkipped() {
  if (savingPref.value || !skippedConcepts.value.length) return
  void savePreferences(dailyMinutes.value, focusChapterId.value, [])
}

function restoreOneSkipped(conceptId: string) {
  if (savingPref.value) return
  void savePreferences(
    dailyMinutes.value,
    focusChapterId.value,
    skippedConcepts.value.filter((id) => id !== conceptId),
  )
}

function conceptName(conceptId: string) {
  return conceptTitles.value[conceptId] || conceptId
}

const summary = computed(() => [
  {
    label: '待补概念',
    value: (plan.value?.summary.total ?? 0) - (plan.value?.summary.mastered ?? 0),
    hint: `薄弱 ${plan.value?.summary.weak ?? 0} · 未练 ${plan.value?.summary.untried ?? 0}`,
    icon: Target,
    tone: 'text-warn',
  },
  {
    label: '已掌握',
    value: plan.value?.summary.mastered ?? 0,
    hint: `覆盖 ${plan.value?.summary.covered ?? 0}/${plan.value?.summary.total ?? 0} · 正确率 ${plan.value?.summary.accuracy ?? 0}%`,
    icon: TrendingUp,
    tone: 'text-success',
  },
  {
    label: '近 7 天练习',
    value: plan.value?.recent_attempts ?? 0,
    hint: '按作答记录统计',
    icon: ListChecks,
    tone: 'text-subink',
  },
])

onMounted(load)
watch(currentKey, load)
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 class="text-[26px] font-semibold leading-tight tracking-[-0.025em]">学习计划</h1>
      </div>
      <button
        class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong hover:text-ink"
        :disabled="loading"
        @click="load"
      >
        <RefreshCw :size="13" :class="loading ? 'animate-spin' : ''" />
        重新规划
      </button>
    </div>

    <div
      v-if="isTeacherAccount"
      class="mt-4 rounded-2xl border border-warn/30 bg-warn/8 px-4 py-2.5 text-[11.5px] text-warn"
    >
      正在以教师身份只读预览学生「{{ current.name || currentKey }}」的学习计划，无法修改该生的计划偏好或暂缓任务。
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

    <div class="mt-4 grid grid-cols-3 gap-2 sm:mt-6 sm:gap-3">
      <section
        v-for="item in summary"
        :key="item.label"
        class="h-full rounded-2xl border border-line bg-surface px-3 py-3 sm:px-5 sm:py-4"
      >
        <div class="flex items-center justify-between gap-1">
          <p class="text-[9.5px] text-muted sm:text-[10.5px]">{{ item.label }}</p>
          <component :is="item.icon" :size="13" :class="item.tone" class="hidden shrink-0 sm:block" />
        </div>
        <p class="mt-1 flex items-baseline gap-1">
          <span class="text-[19px] font-semibold leading-none tracking-tight sm:text-[26px]" :class="item.tone">{{ item.value }}</span>
        </p>
        <p class="mt-1 line-clamp-2 text-[9px] leading-snug text-muted sm:text-[10px]">{{ item.hint }}</p>
      </section>
    </div>

    <section v-if="!isTeacherAccount" class="mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-1.5 text-[12px] font-semibold text-ink">
          <SlidersHorizontal :size="13" class="text-brand" />
          计划调节
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <div class="flex items-center gap-1 rounded-full border border-line bg-tint-soft p-0.5">
            <span class="px-2 text-[10px] text-muted">每日预算</span>
            <button
              v-for="m in MINUTE_PRESETS"
              :key="m"
              type="button"
              class="rounded-full px-2 py-0.5 text-[10.5px] font-medium transition"
              :class="dailyMinutes === m ? 'bg-ink text-canvas' : 'text-subink hover:text-ink'"
              :disabled="savingPref"
              @click="setDailyMinutes(m)"
            >
              {{ m }}m
            </button>
          </div>
          <select
            :value="focusChapterId"
            :disabled="savingPref || !plan?.chapters?.length"
            class="h-7 rounded-full border border-line bg-tint-soft px-3 text-[10.5px] text-subink outline-none focus:border-brand/50"
            @change="onFocusChapterChange"
          >
            <option value="">聚焦章节：全部</option>
            <option v-for="ch in plan?.chapters ?? []" :key="ch.chapter_id" :value="ch.chapter_id">
              {{ ch.title }}
            </option>
          </select>
          <button
            v-if="skippedConcepts.length"
            type="button"
            class="pill-btn h-7 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink hover:border-line-strong hover:text-ink"
            :disabled="savingPref"
            @click="restoreSkipped"
          >
            <RotateCcw :size="11" />
            已暂缓 {{ skippedConcepts.length }} 个 · 恢复全部
          </button>
        </div>
      </div>
      <div v-if="skippedConcepts.length" class="mt-3 flex flex-wrap items-center gap-1.5 border-t border-line pt-3">
        <span class="text-[10px] text-muted">已暂缓：</span>
        <button
          v-for="cid in skippedConcepts"
          :key="cid"
          type="button"
          class="inline-flex items-center gap-1 rounded-full border border-line bg-tint-soft px-2.5 py-0.5 text-[10.5px] text-subink transition-colors hover:border-brand/40 hover:text-brand disabled:opacity-50"
          :disabled="savingPref"
          title="点击恢复该概念"
          @click="restoreOneSkipped(cid)"
        >
          <span>{{ conceptName(cid) }}</span>
          <X :size="10" />
        </button>
      </div>
      <p v-if="prefError" class="mt-2 text-[11px] text-warn">{{ prefError }}</p>
    </section>

    <section class="mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <div class="flex items-center justify-between">
        <h2 class="flex items-center gap-1.5 text-[13px] font-semibold">
          <Sparkles :size="13" class="text-brand" />
          今天先做这几件
        </h2>
        <span class="text-[10px] text-muted">
          按优先级排序 · 预计 {{ plan?.tasks.reduce((s, t) => s + t.minutes, 0) ?? 0 }} / {{ dailyMinutes }} 分钟
        </span>
      </div>
      <p v-if="plan?.stages?.[0]?.goal" class="mt-1 text-[11px] text-muted">{{ plan.stages[0].goal }}</p>

      <div v-if="loading && !plan" class="py-10 text-center text-[12px] text-muted">正在按你的记录排计划…</div>
      <div v-else-if="!plan?.tasks.length" class="py-10 text-center">
        <p class="text-[13px] font-medium text-ink">暂时没有要补的概念</p>
        <p class="mt-1 text-[11px] text-muted">
          {{ skippedConcepts.length ? '部分概念已被暂缓，可在上方点击「恢复全部」。' : '去练习中心做一组题，或先去知识库补齐课件，这里就会长出任务。' }}
        </p>
      </div>

      <ol v-else class="mt-3 space-y-2">
        <li v-for="(task, index) in plan.tasks" :key="task.concept_id ?? task.assignment_id ?? index">
          <PlanTaskItem :task="task" :index="index" :skippable="!isTeacherAccount" @skip="skipConcept" />
        </li>
      </ol>
    </section>

    <section v-if="plan?.stages?.[1]?.tasks?.length" class="mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <div class="flex items-center justify-between">
        <h2 class="text-[13px] font-semibold">接下来</h2>
        <span class="text-[10px] text-muted">预计 {{ plan.stages?.[1]?.minutes ?? 0 }} 分钟</span>
      </div>
      <ul class="mt-3 space-y-2">
        <li v-for="(task, index) in plan.stages?.[1]?.tasks ?? []" :key="task.concept_id ?? task.assignment_id ?? index">
          <PlanTaskItem :task="task" :skippable="!isTeacherAccount" @skip="skipConcept" />
        </li>
      </ul>
    </section>

    <section class="mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <div class="flex items-center justify-between">
        <h2 class="text-[13px] font-semibold">章节进度</h2>
        <span class="text-[10px] text-muted">进度条按章节正确率绘制（未练显示 0%）</span>
      </div>
      <ul class="mt-3 space-y-3">
        <li v-for="chapter in plan?.chapters ?? []" :key="chapter.chapter_id">
          <div class="flex items-center justify-between text-[11px]">
            <span class="text-subink">{{ chapter.title }}</span>
            <span class="font-mono text-[10px] text-muted">
              {{
                chapter.concepts
                  ? chapter.covered
                    ? `覆盖 ${chapter.covered}/${chapter.concepts} · 正确率 ${chapter.rate}%`
                    : `覆盖 0/${chapter.concepts} · 未练`
                  : '暂无知识点'
              }}
            </span>
          </div>
          <div class="mt-1.5 h-1.5 overflow-hidden rounded-full bg-tint">
            <div
              class="h-full rounded-full transition-all duration-500"
              :class="
                !chapter.covered
                  ? 'bg-tint'
                  : chapter.rate >= 80
                    ? 'bg-success/70'
                    : chapter.rate >= 55
                      ? 'bg-brand/70'
                      : 'bg-warn/75'
              "
              :style="{ width: (chapter.covered ? chapter.rate : 0) + '%' }"
            />
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>
