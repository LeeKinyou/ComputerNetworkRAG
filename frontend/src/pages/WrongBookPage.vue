<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { RouterLink, useRouter } from 'vue-router'
import {
  ArrowRight,
  BookMarked,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  RotateCcw,
  Search,
  Sparkles,
  X,
  XCircle,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import type { WrongBook, WrongBookItem } from '@/api/client'
import { useStudent } from '@/composables/useStudent'

const router = useRouter()
const { currentKey } = useStudent()
const data = ref<WrongBook | null>(null)
const loading = ref(false)
const loadError = ref('')
const activeTab = ref<'unresolved' | 'solved'>('unresolved')
const chapterFilter = ref('')
const keyword = ref('')
const expanded = reactive<Record<string, boolean>>({})
const collapsedGroups = reactive<Record<string, boolean>>({})
let loadSeq = 0

async function load() {
  const seq = ++loadSeq
  loading.value = true
  loadError.value = ''
  try {
    const q = currentKey.value ? `?user_key=${currentKey.value}` : ''
    const res = await api.get<WrongBook>(`/practice/wrongbook${q}`)
    if (seq !== loadSeq) return
    data.value = res
  } catch {
    if (seq !== loadSeq) return
    data.value = null
    loadError.value = '错题本加载失败，请确认服务正常后重试。'
  } finally {
    if (seq === loadSeq) loading.value = false
  }
}

function toggleExpand(questionId: string) {
  expanded[questionId] = !expanded[questionId]
}

function toggleGroup(key: string) {
  collapsedGroups[key] = !collapsedGroups[key]
}

function retryQuestion(questionId: string) {
  router.push({ path: '/practice', query: { questions: questionId } })
}

function retryGroup(questionIds: string[]) {
  if (!questionIds.length) return
  router.push({ path: '/practice', query: { questions: questionIds.slice(0, 30).join(',') } })
}

function retryConcept(conceptId: string | null) {
  router.push({ path: '/practice', query: conceptId ? { concept: conceptId } : {} })
}

/** 错题重做：把当前待复习题（最多 30 道）带进练习页。 */
const retryAllCount = computed(() => Math.min(data.value?.items.length ?? 0, 30))
const retryAllLink = computed(() => {
  const items = data.value?.items ?? []
  if (!items.length) return '/practice'
  return `/practice?questions=${items
    .slice(0, 30)
    .map((item) => item.question_id)
    .join(',')}`
})

function ask(item: WrongBookItem) {
  const lines = [
    item.expected
      ? `请帮我讲清楚下面这道题为什么选 ${item.expected}${item.last_answer && item.last_answer !== item.expected ? `，以及我选的 ${item.last_answer} 错在哪里` : ''}：`
      : '请帮我详细解析下面这道题：',
    `题干：${item.stem}`,
  ]
  if (item.options?.length) {
    lines.push('选项：' + item.options.map((opt) => `${opt.key}. ${opt.text}`).join('；'))
  }
  router.push({ path: '/chat', query: { q: lines.join('\n') } })
}

function formatDay(value?: string | null) {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return ''
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

const chapterOptions = computed(() => {
  const map = new Map<string, string>()
  for (const item of [...(data.value?.items ?? []), ...(data.value?.solved_items ?? [])]) {
    if (item.chapter_id && item.chapter_title) map.set(item.chapter_id, item.chapter_title)
  }
  return [...map.entries()].map(([id, title]) => ({ id, title }))
})

function matchesFilter(item: WrongBookItem): boolean {
  if (chapterFilter.value && item.chapter_id !== chapterFilter.value) return false
  const kw = keyword.value.trim().toLowerCase()
  if (!kw) return true
  return (
    item.stem.toLowerCase().includes(kw) ||
    item.concept_title.toLowerCase().includes(kw) ||
    item.chapter_title.toLowerCase().includes(kw)
  )
}

const filteredGroups = computed(() => {
  const groups = data.value?.groups ?? []
  return groups
    .map((group) => ({
      ...group,
      items: group.items.filter(matchesFilter),
    }))
    .filter((group) => group.items.length > 0)
})

const filteredSolved = computed(() => (data.value?.solved_items ?? []).filter(matchesFilter))

const summary = computed(() => [
  { label: '待复习', value: data.value?.unresolved ?? 0, unit: '题', hint: '最近一次仍答错', tone: 'text-warn' },
  { label: '已纠正', value: data.value?.solved ?? 0, unit: '题', hint: '错过但已答对', tone: 'text-success' },
  { label: '涉及知识点', value: data.value?.concepts_affected ?? 0, unit: '个', hint: '按概念聚合', tone: 'text-subink' },
])

onMounted(load)
watch(currentKey, load)
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 class="text-[26px] font-semibold leading-tight tracking-[-0.025em]">错题本</h1>
      </div>
      <RouterLink
        :to="retryAllLink"
        class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong hover:text-ink"
      >
        <span v-if="data && data.unresolved > retryAllCount">
          重做前 {{ retryAllCount }} 道错题（共 {{ data.unresolved }} 道）
        </span>
        <span v-else-if="retryAllCount">重做这 {{ retryAllCount }} 道错题</span>
        <span v-else>去练习</span>
        <ArrowRight :size="13" />
      </RouterLink>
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
        <RotateCcw :size="11" />
        重试
      </button>
    </div>

    <div class="mt-4 grid grid-cols-3 gap-2 sm:mt-6 sm:gap-3">
      <section
        v-for="item in summary"
        :key="item.label"
        class="h-full rounded-2xl border border-line bg-surface px-3 py-3 sm:px-5 sm:py-4"
      >
        <p class="text-[9.5px] text-muted sm:text-[10.5px]">{{ item.label }}</p>
        <p class="mt-1 flex items-baseline gap-1">
          <span class="text-[19px] font-semibold leading-none tracking-tight sm:text-[26px]" :class="item.tone">{{ item.value }}</span>
          <span class="text-[9px] text-muted sm:text-[10.5px]">{{ item.unit }}</span>
        </p>
        <p class="mt-1 line-clamp-2 text-[9px] leading-snug text-muted sm:mt-1.5 sm:text-[10px]">{{ item.hint }}</p>
      </section>
    </div>

    <div class="mt-4 flex flex-wrap items-center justify-between gap-2.5 sm:mt-5">
      <div class="flex items-center gap-0.5 rounded-full bg-tint p-0.5">
        <button
          type="button"
          class="rounded-full px-3 py-1 text-[11px] transition-colors"
          :class="activeTab === 'unresolved' ? 'bg-surface font-medium text-ink shadow-sm' : 'text-muted hover:text-subink'"
          @click="activeTab = 'unresolved'"
        >
          待复习（{{ data?.unresolved ?? 0 }}）
        </button>
        <button
          type="button"
          class="rounded-full px-3 py-1 text-[11px] transition-colors"
          :class="activeTab === 'solved' ? 'bg-surface font-medium text-ink shadow-sm' : 'text-muted hover:text-subink'"
          @click="activeTab = 'solved'"
        >
          已纠正（{{ data?.solved ?? 0 }}）
        </button>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <select
          v-if="chapterOptions.length"
          v-model="chapterFilter"
          aria-label="按章节筛选错题"
          class="h-8 rounded-full border border-line bg-surface px-3 text-[11px] text-subink outline-none focus:border-brand/50"
        >
          <option value="">全部章节</option>
          <option v-for="ch in chapterOptions" :key="ch.id" :value="ch.id">{{ ch.title }}</option>
        </select>
        <div class="relative">
          <Search :size="12.5" class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
          <input
            v-model="keyword"
            type="text"
            placeholder="搜题干或知识点"
            class="h-8 w-[170px] rounded-full border border-line bg-surface pl-8 pr-7 text-[11px] text-ink outline-none placeholder:text-muted focus:border-brand/50 sm:w-[200px]"
          />
          <button
            v-if="keyword"
            type="button"
            aria-label="清空搜索"
            class="absolute right-2 top-1/2 -translate-y-1/2 text-muted hover:text-ink"
            @click="keyword = ''"
          >
            <X :size="11.5" />
          </button>
        </div>
      </div>
    </div>

    <div v-if="loading && !data" class="mt-6 rounded-2xl border border-line bg-surface px-5 py-10 text-center text-[12px] text-muted">
      正在整理错题…
    </div>

    <!-- ==================== Tab 1：待复习错题 ==================== -->
    <template v-else-if="activeTab === 'unresolved'">
      <div
        v-if="!data || !data.groups.length"
        class="mt-5 rounded-2xl border border-line bg-surface px-5 py-14 text-center"
      >
        <span class="mx-auto grid h-11 w-11 place-items-center rounded-full bg-success/10 text-success">
          <CircleCheck :size="20" />
        </span>
        <p class="mt-3 text-[13px] font-medium text-ink">暂时没有待复习的错题</p>
        <p class="mt-1 text-[11px] text-muted">练习里答错的题会自动收进这里，答对一次就移入「已纠正」。</p>
        <button
          class="pill-btn mx-auto mt-4 h-8 bg-ink px-4 text-[11px] text-canvas"
          @click="router.push('/practice')"
        >
          做一组练习
        </button>
      </div>

      <div
        v-else-if="!filteredGroups.length"
        class="mt-5 rounded-2xl border border-line bg-surface px-5 py-10 text-center text-[11.5px] text-muted"
      >
        当前筛选条件下没有匹配的待复习错题。
      </div>

      <div v-else class="mt-4 space-y-3">
        <section
          v-for="group in filteredGroups"
          :key="group.concept_id ?? group.title"
          class="rounded-2xl border border-line bg-surface p-4 sm:p-5"
        >
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="flex items-center gap-2.5">
              <button
                type="button"
                class="grid h-7 w-7 place-items-center rounded-lg bg-brand-soft text-brand"
                :aria-label="collapsedGroups[group.concept_id ?? group.title] ? '展开分组' : '收起分组'"
                @click="toggleGroup(group.concept_id ?? group.title)"
              >
                <ChevronRight v-if="collapsedGroups[group.concept_id ?? group.title]" :size="14" />
                <BookMarked v-else :size="14" />
              </button>
              <div>
                <RouterLink
                  v-if="group.concept_id"
                  :to="{ path: `/learn/${group.concept_id}`, query: { from: 'wrongbook' } }"
                  class="text-[14px] font-semibold leading-tight text-ink hover:text-brand"
                >
                  {{ group.title }}
                </RouterLink>
                <h2 v-else class="text-[14px] font-semibold leading-tight">{{ group.title }}</h2>
                <p class="mt-0.5 text-[10.5px] text-muted">{{ group.chapter_title }}</p>
              </div>
            </div>
            <div class="flex shrink-0 flex-wrap items-center justify-end gap-1.5">
              <button
                class="pill-btn h-7 border border-line bg-tint-soft px-2.5 text-[10.5px] text-subink hover:border-line-strong hover:text-ink"
                @click="retryGroup(group.items.map((item) => item.question_id))"
              >
                <RotateCcw :size="11" />
                重做本组（{{ group.items.length }}）
              </button>
              <button
                v-if="group.concept_id"
                class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-muted hover:border-brand/40 hover:text-brand"
                @click="retryConcept(group.concept_id)"
              >
                练同类题
              </button>
              <span class="rounded-full bg-warn/10 px-2 py-0.5 text-[10px] font-medium text-warn">
                待复习 {{ group.items.length }}
              </span>
            </div>
          </div>

          <ul v-if="!collapsedGroups[group.concept_id ?? group.title]" class="mt-3 divide-y divide-line">
            <li v-for="item in group.items" :key="item.question_id" class="py-3">
              <div class="flex flex-wrap items-start gap-3 sm:gap-4">
                <button
                  type="button"
                  class="min-w-0 flex-1 text-left"
                  @click="toggleExpand(item.question_id)"
                >
                  <p
                    class="text-[12.5px] leading-relaxed text-subink hover:text-ink"
                    :class="expanded[item.question_id] ? '' : 'line-clamp-2'"
                  >
                    {{ item.stem }}
                  </p>
                  <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted">
                    <span>错 {{ item.wrong }} 次 · 共作答 {{ item.attempts }} 次</span>
                    <span v-if="item.last_wrong_at">· 最近错于 {{ formatDay(item.last_wrong_at) }}</span>
                    <span class="inline-flex items-center gap-0.5 text-brand">
                      <ChevronDown
                        :size="11"
                        class="transition-transform"
                        :class="expanded[item.question_id] ? 'rotate-180' : ''"
                      />
                      {{ expanded[item.question_id] ? '收起解析' : '展开选项与解析' }}
                    </span>
                  </p>
                </button>
                <div class="flex w-full shrink-0 items-center justify-end gap-1.5 sm:w-auto">
                  <button
                    class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink hover:border-line-strong hover:text-ink"
                    @click="retryQuestion(item.question_id)"
                  >
                    <RotateCcw :size="11" />
                    重练本题
                  </button>
                  <button
                    class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink hover:border-brand/40 hover:text-brand"
                    @click="ask(item)"
                  >
                    <CircleHelp :size="11" />
                    问助教
                  </button>
                </div>
              </div>

              <div
                v-if="expanded[item.question_id]"
                class="mt-3 space-y-2 rounded-xl border border-line bg-tint-soft p-3.5 text-[11.5px]"
              >
                <ul v-if="item.options?.length" class="space-y-1.5">
                  <li
                    v-for="opt in item.options"
                    :key="opt.key"
                    class="flex items-start gap-2 rounded-lg border px-2.5 py-1.5"
                    :class="
                      opt.key === item.expected
                        ? 'border-success/45 bg-success/8 text-ink'
                        : opt.key === item.last_answer
                          ? 'border-[#E36A6A]/45 bg-[#E36A6A]/8 text-subink'
                          : 'border-line/70 bg-surface text-muted'
                    "
                  >
                    <span class="font-mono text-[10.5px] font-medium">{{ opt.key }}.</span>
                    <span class="flex-1">{{ opt.text }}</span>
                    <CheckCircle2 v-if="opt.key === item.expected" :size="13" class="mt-0.5 shrink-0 text-success" />
                    <XCircle
                      v-else-if="opt.key === item.last_answer"
                      :size="13"
                      class="mt-0.5 shrink-0 text-[#E36A6A]"
                    />
                  </li>
                </ul>
                <div class="flex flex-wrap items-center gap-3 text-[10.5px]">
                  <span v-if="item.last_answer" class="text-[#E36A6A]">上次选：{{ item.last_answer }}</span>
                  <span v-if="item.expected" class="font-medium text-success">正确答案：{{ item.expected }}</span>
                </div>
                <p v-if="item.explanation" class="leading-relaxed text-subink">{{ item.explanation }}</p>
                <p v-if="item.source" class="text-[10px] text-muted">出处：{{ item.source }}</p>
              </div>
            </li>
          </ul>
        </section>

        <p class="flex items-center gap-1.5 px-1 pt-1 text-[10px] text-muted">
          <Sparkles :size="11" />
          点击题干可展开完整选项与解析，点击「重练本题」精准重做，答对一次自动移入「已纠正」。
        </p>
      </div>
    </template>

    <!-- ==================== Tab 2：已纠正错题 ==================== -->
    <template v-else>
      <div
        v-if="!filteredSolved.length"
        class="mt-5 rounded-2xl border border-line bg-surface px-5 py-12 text-center text-[11.5px] text-muted"
      >
        {{ data?.solved ? '当前筛选条件下没有已纠正的错题。' : '还没有从错题里纠正过来的题目，重做错题并答对后会出现在这里。' }}
      </div>

      <section v-else class="mt-4 rounded-2xl border border-line bg-surface p-4 sm:p-5">
        <ul class="divide-y divide-line">
          <li v-for="item in filteredSolved" :key="item.question_id" class="py-3">
            <div class="flex flex-wrap items-start gap-3 sm:gap-4">
              <button
                type="button"
                class="min-w-0 flex-1 text-left"
                @click="toggleExpand(`solved:${item.question_id}`)"
              >
                <div class="flex items-center gap-2">
                  <span class="rounded-full bg-success/12 px-2 py-0.5 text-[9.5px] font-medium text-success">已纠正</span>
                  <span class="text-[10.5px] text-muted">{{ item.concept_title }} · {{ item.chapter_title }}</span>
                </div>
                <p
                  class="mt-1 text-[12.5px] leading-relaxed text-subink hover:text-ink"
                  :class="expanded[`solved:${item.question_id}`] ? '' : 'line-clamp-2'"
                >
                  {{ item.stem }}
                </p>
                <p class="mt-1 text-[10px] text-muted">
                  曾错 {{ item.wrong }} 次 · 共作答 {{ item.attempts }} 次
                  <template v-if="item.solved_at"> · 纠正于 {{ formatDay(item.solved_at) }}</template>
                </p>
              </button>
              <div class="flex shrink-0 items-center gap-1.5">
                <button
                  class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink hover:border-line-strong hover:text-ink"
                  @click="retryQuestion(item.question_id)"
                >
                  <RotateCcw :size="11" />
                  再巩固
                </button>
                <button
                  class="pill-btn h-7 border border-line bg-surface px-2.5 text-[10.5px] text-subink hover:border-brand/40 hover:text-brand"
                  @click="ask(item)"
                >
                  <CircleHelp :size="11" />
                  问助教
                </button>
              </div>
            </div>

            <div
              v-if="expanded[`solved:${item.question_id}`]"
              class="mt-3 space-y-2 rounded-xl border border-line bg-tint-soft p-3.5 text-[11.5px]"
            >
              <ul v-if="item.options?.length" class="space-y-1.5">
                <li
                  v-for="opt in item.options"
                  :key="opt.key"
                  class="flex items-start gap-2 rounded-lg border px-2.5 py-1.5"
                  :class="
                    opt.key === item.expected
                      ? 'border-success/45 bg-success/8 text-ink'
                      : 'border-line/70 bg-surface text-muted'
                  "
                >
                  <span class="font-mono text-[10.5px] font-medium">{{ opt.key }}.</span>
                  <span class="flex-1">{{ opt.text }}</span>
                  <CheckCircle2 v-if="opt.key === item.expected" :size="13" class="mt-0.5 shrink-0 text-success" />
                </li>
              </ul>
              <p v-if="item.explanation" class="leading-relaxed text-subink">{{ item.explanation }}</p>
              <p v-if="item.source" class="text-[10px] text-muted">出处：{{ item.source }}</p>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
