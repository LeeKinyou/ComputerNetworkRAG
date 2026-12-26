<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import {
  ArrowRight,
  BookMarked,
  BookOpen,
  Calculator,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  CircleHelp,
  Eye,
  ListChecks,
  Loader2,
  RotateCcw,
  Sparkles,
  X,
  XCircle,
} from 'lucide-vue-next'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ApiError, api } from '@/api/client'
import type {
  AttemptResult,
  ErrorTypeStat,
  PracticeQuestion,
  SubnetDrillCheckResult,
  SubnetDrillItem,
} from '@/api/client'
import { useAuth } from '@/composables/useAuth'
import { useStudent } from '@/composables/useStudent'

interface SkippedReveal {
  expected: string
  explanation: string
  source: string
}

const COURSE_ID = 'course_cn'
const route = useRoute()
const router = useRouter()
const { currentKey } = useStudent()
const { isTeacherAccount } = useAuth()

const practiceMode = ref<'choice' | 'subnet'>(route.query.mode === 'subnet' ? 'subnet' : 'choice')

const chapters = ref<{ id: string; title: string }[]>([])
const conceptTitleMap = ref<Record<string, string>>({})
const chapterId = ref(typeof route.query.chapter === 'string' ? route.query.chapter : '')
const conceptId = ref(typeof route.query.concept === 'string' ? route.query.concept : '')
const conceptIds = ref<string[]>(
  typeof route.query.concepts === 'string'
    ? route.query.concepts.split(',').map((item) => item.trim()).filter(Boolean)
    : [],
)
// 错题本「重做这 N 道错题」带过来的题目集合
const questionIds = ref<string[]>(
  typeof route.query.questions === 'string'
    ? route.query.questions.split(',').map((item) => item.trim()).filter(Boolean)
    : [],
)
const questions = ref<PracticeQuestion[]>([])
const index = ref(0)
const answers = reactive<Record<string, string>>({})
const results = reactive<Record<string, AttemptResult>>({})
const skipped = reactive<Record<string, SkippedReveal>>({})
const loading = ref(false)
const submitting = ref(false)
const revealing = ref(false)
const finished = ref(false)
const toast = ref('')
let toastTimer: number | null = null
const recommended = ref(false)
const preview = ref('')
const cumulative = ref<{ total: number; correct: number; rate: number } | null>(null)
let startSeq = 0
let drillSeq = 0
let syncingUrl = false

/* ---------- 子网计算训练状态 ---------- */
const drills = ref<SubnetDrillItem[]>([])
const drillIndex = ref(0)
const drillLoading = ref(false)
const drillError = ref('')
const drillSubmitting = ref(false)
const drillRevealing = ref(false)
const drillFinished = ref(false)
const drillInputs = reactive<
  Record<string, { network: string; broadcast: string; usable: string }>
>({})
const drillResults = reactive<Record<string, SubnetDrillCheckResult>>({})
const drillSkipped = reactive<Record<string, SubnetDrillCheckResult>>({})
const myDrillTotal = ref(0)
const myDrillWrong = ref(0)
const myDrillErrors = ref<ErrorTypeStat[]>([])

const activeConceptTitle = computed(() =>
  conceptId.value ? conceptTitleMap.value[conceptId.value] || conceptId.value : '',
)

async function loadMyDrillStats() {
  try {
    const q = !isTeacherAccount.value && currentKey.value ? `?user_key=${currentKey.value}` : ''
    const res = await api.get<{ total_drills: number; wrong_drills: number; items: ErrorTypeStat[] }>(
      `/analytics/error-types${q}`,
    )
    myDrillTotal.value = res.total_drills ?? 0
    myDrillWrong.value = res.wrong_drills ?? 0
    myDrillErrors.value = (res.items ?? []).filter((item) => item.count > 0)
  } catch {
    myDrillTotal.value = 0
    myDrillWrong.value = 0
    myDrillErrors.value = []
  }
}

const current = computed(() => questions.value[index.value])
const currentResult = computed(() => (current.value ? results[current.value.id] : undefined))
const currentSkipped = computed(() => (current.value ? skipped[current.value.id] : undefined))
const currentLocked = computed(() => Boolean(currentResult.value || currentSkipped.value))
const selected = computed(() => (current.value ? answers[current.value.id] ?? '' : ''))
const answeredCount = computed(() => Object.keys(results).length)
const skippedCount = computed(() => Object.keys(skipped).length)
const handledCount = computed(() => answeredCount.value + skippedCount.value)
const correctCount = computed(() => Object.values(results).filter((item) => item.correct).length)
const accuracy = computed(() =>
  answeredCount.value ? Math.round((correctCount.value / answeredCount.value) * 100) : 0,
)
const wrongList = computed(() =>
  questions.value.filter((question) => results[question.id] && !results[question.id].correct),
)
const skippedList = computed(() => questions.value.filter((question) => Boolean(skipped[question.id])))
const resultComment = computed(() => {
  if (!answeredCount.value) {
    return '本组题目均已跳过，建议回看解析后再试做一轮检验掌握度。'
  }
  if (skippedCount.value > 0 && answeredCount.value < Math.ceil(questions.value.length / 2)) {
    return `本组仅正式作答 ${answeredCount.value}/${questions.value.length} 题（跳过 ${skippedCount.value} 题），建议把跳过的题也重做一遍。`
  }
  if (accuracy.value >= 80) return '掌握得不错，可以挑战更难的章节或进入下一知识点。'
  if (accuracy.value >= 60) return '基础题基本稳了，把错题和跳过的题再巩固一轮。'
  return '建议先回看错题解析或概念导学，再去问答里追问薄弱环节。'
})
const progress = computed(() =>
  questions.value.length ? Math.round((handledCount.value / questions.value.length) * 100) : 0,
)
const isLast = computed(() => index.value === questions.value.length - 1)

/* 子网训练派生状态 */
const currentDrill = computed(() => drills.value[drillIndex.value])
const currentDrillResult = computed(() =>
  currentDrill.value ? drillResults[currentDrill.value.id] : undefined,
)
const currentDrillSkipped = computed(() =>
  currentDrill.value ? drillSkipped[currentDrill.value.id] : undefined,
)
const currentDrillLocked = computed(() =>
  Boolean(currentDrillResult.value || currentDrillSkipped.value),
)
const currentDrillForm = computed(() => {
  const d = currentDrill.value
  if (!d) return { network: '', broadcast: '', usable: '' }
  if (!drillInputs[d.id]) drillInputs[d.id] = { network: '', broadcast: '', usable: '' }
  return drillInputs[d.id]
})
const drillDoneCount = computed(
  () => Object.keys(drillResults).length + Object.keys(drillSkipped).length,
)
const drillAnsweredCount = computed(() => Object.keys(drillResults).length)
const drillCorrectCount = computed(
  () => Object.values(drillResults).filter((item) => item.correct).length,
)
const drillAccuracy = computed(() =>
  drillAnsweredCount.value ? Math.round((drillCorrectCount.value / drillAnsweredCount.value) * 100) : 0,
)
const drillWrongList = computed(() =>
  drills.value.filter((item) => drillResults[item.id] && !drillResults[item.id].correct),
)
const drillProgress = computed(() =>
  drills.value.length ? Math.round((drillDoneCount.value / drills.value.length) * 100) : 0,
)
const isLastDrill = computed(() => drillIndex.value === drills.value.length - 1)

const difficultyLabel: Record<string, string> = { easy: '基础', medium: '进阶', hard: '挑战' }

function notify(text: string) {
  toast.value = text
  if (toastTimer !== null) window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => {
    toast.value = ''
    toastTimer = null
  }, 2400)
}

function syncUrlQuery(nextQuery: Record<string, string>) {
  syncingUrl = true
  void router.replace({ path: '/practice', query: nextQuery }).finally(() => {
    window.setTimeout(() => {
      syncingUrl = false
    }, 0)
  })
}

async function loadChapters() {
  const [chRes, cRes] = await Promise.allSettled([
    api.get<{ items: { id: string; title: string }[] }>(`/courses/${COURSE_ID}/chapters`),
    api.get<{ items: { id: string; title: string }[] }>(`/courses/${COURSE_ID}/concepts`),
  ])
  chapters.value = chRes.status === 'fulfilled' ? chRes.value.items : []
  if (cRes.status === 'fulfilled') {
    const map: Record<string, string> = {}
    for (const c of cRes.value.items ?? []) map[c.id] = c.title
    conceptTitleMap.value = map
  }
}

async function loadCumulative() {
  try {
    const q = currentKey.value ? `?user_key=${currentKey.value}` : ''
    const stats = await api.get<{ total: number; correct: number; rate: number }>(
      `/practice/stats${q}`,
    )
    cumulative.value = { total: stats.total, correct: stats.correct, rate: stats.rate }
  } catch {
    cumulative.value = null
  }
}

async function start() {
  const seq = ++startSeq
  loading.value = true
  finished.value = false
  recommended.value = false
  index.value = 0
  for (const key of Object.keys(answers)) delete answers[key]
  for (const key of Object.keys(results)) delete results[key]
  for (const key of Object.keys(skipped)) delete skipped[key]
  void loadCumulative()
  try {
    const limitVal = questionIds.value.length ? Math.min(30, questionIds.value.length) : 10
    const params = [`limit=${limitVal}`, 'shuffle=true']
    if (questionIds.value.length) params.push(`question_ids=${questionIds.value.join(',')}`)
    if (chapterId.value) params.push(`chapter_id=${chapterId.value}`)
    if (conceptId.value) params.push(`concept_id=${conceptId.value}`)
    if (conceptIds.value.length) params.push(`concept_ids=${conceptIds.value.join(',')}`)
    const result = await api.get<{ items: PracticeQuestion[] }>(`/questions?${params.join('&')}`)
    if (seq !== startSeq) return
    questions.value = result.items
    if (!result.items.length && questionIds.value.length) {
      questionIds.value = []
      notify('这些错题已在题库中移除，已切到全部章节')
      await start()
      return
    }
    if (!result.items.length && conceptIds.value.length) {
      conceptIds.value = []
      notify('这些知识点暂无题目，已切到全部章节')
      await start()
      return
    }
    if (!result.items.length && conceptId.value) {
      conceptId.value = ''
      notify('这个知识点暂无独立题目，已切到本章')
      await start()
      return
    }
    if (!result.items.length) {
      notify(conceptId.value ? '这个知识点暂无独立题目，试试整个章节' : '这个章节暂时没有题目')
    }
  } catch (error) {
    if (seq !== startSeq) return
    notify(error instanceof ApiError ? error.message : '组卷失败，请稍后再试')
  } finally {
    if (seq === startSeq) loading.value = false
  }
}

function clearSubnetState() {
  drills.value = []
  drillIndex.value = 0
  drillFinished.value = false
  drillError.value = ''
  for (const key of Object.keys(drillInputs)) delete drillInputs[key]
  for (const key of Object.keys(drillResults)) delete drillResults[key]
  for (const key of Object.keys(drillSkipped)) delete drillSkipped[key]
}

async function startSubnetDrill() {
  const seq = ++drillSeq
  drillLoading.value = true
  drillFinished.value = false
  drillError.value = ''
  drillIndex.value = 0
  for (const key of Object.keys(drillInputs)) delete drillInputs[key]
  for (const key of Object.keys(drillResults)) delete drillResults[key]
  for (const key of Object.keys(drillSkipped)) delete drillSkipped[key]
  try {
    const res = await api.get<{ items: SubnetDrillItem[] }>('/practice/subnet-drill?count=5')
    if (seq !== drillSeq) return
    drills.value = res.items ?? []
    for (const item of drills.value) {
      drillInputs[item.id] = { network: '', broadcast: '', usable: '' }
    }
    if (!drills.value.length) {
      drillError.value = '暂未获取到子网计算题，请点击重新加载。'
    }
  } catch (error) {
    if (seq !== drillSeq) return
    drillError.value = error instanceof ApiError ? error.message : '加载子网计算题失败，请重试。'
    notify(drillError.value)
  } finally {
    if (seq === drillSeq) drillLoading.value = false
  }
}

function switchMode(nextMode: 'choice' | 'subnet', syncRoute = true) {
  practiceMode.value = nextMode
  if (syncRoute) {
    if (nextMode === 'subnet') {
      syncUrlQuery({ mode: 'subnet' })
    } else {
      const q: Record<string, string> = {}
      if (chapterId.value) q.chapter = chapterId.value
      if (conceptId.value) q.concept = conceptId.value
      syncUrlQuery(q)
    }
  }
  if (nextMode === 'subnet') {
    void loadMyDrillStats()
    if (!drills.value.length) void startSubnetDrill()
  }
}

function selectChapterFilter(nextChapter: string) {
  chapterId.value = nextChapter
  conceptId.value = ''
  conceptIds.value = []
  questionIds.value = []
  syncUrlQuery(nextChapter ? { chapter: nextChapter } : {})
  void start()
}

function clearConceptFilter() {
  conceptId.value = ''
  conceptIds.value = []
  questionIds.value = []
  syncUrlQuery(chapterId.value ? { chapter: chapterId.value } : {})
  void start()
}

function choose(key: string) {
  if (!current.value || currentLocked.value) return
  answers[current.value.id] = key
}

async function recommend() {
  const seq = ++startSeq
  practiceMode.value = 'choice'
  loading.value = true
  finished.value = false
  index.value = 0
  chapterId.value = ''
  conceptId.value = ''
  conceptIds.value = []
  questionIds.value = []
  syncUrlQuery({})
  for (const key of Object.keys(answers)) delete answers[key]
  for (const key of Object.keys(results)) delete results[key]
  for (const key of Object.keys(skipped)) delete skipped[key]
  try {
    const q = currentKey.value ? `&user_key=${currentKey.value}` : ''
    const result = await api.get<{ items: PracticeQuestion[] }>(
      `/questions/recommended?limit=10${q}`,
    )
    if (seq !== startSeq) return
    questions.value = result.items
    recommended.value = true
    if (!result.items.length) notify('暂时没有可推荐的题目')
  } catch (error) {
    if (seq !== startSeq) return
    notify(error instanceof ApiError ? error.message : '推荐失败，请稍后再试')
  } finally {
    if (seq === startSeq) loading.value = false
  }
}

async function submit() {
  const question = current.value
  if (!question || !selected.value || submitting.value || currentLocked.value) return
  submitting.value = true
  try {
    const result = await api.post<AttemptResult>('/practice/attempts', {
      question_id: question.id,
      answer: selected.value,
      user_key: isTeacherAccount.value ? undefined : currentKey.value || undefined,
      dry_run: isTeacherAccount.value,
    })
    results[question.id] = result
    if (!result.dry_run) cumulative.value = result.stats
    if (result.correct) notify(result.dry_run ? '答对了（演示模式不计入学生记录）' : '答对了')
    else notify(result.dry_run ? '已展示解析（演示模式不计入错题）' : '记下来，稍后复习')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '提交失败')
  } finally {
    submitting.value = false
  }
}

async function skipAndReveal() {
  const question = current.value
  if (!question || revealing.value || currentLocked.value) return
  revealing.value = true
  try {
    const res = await api.get<SkippedReveal>(`/questions/${question.id}/reveal`)
    skipped[question.id] = res
    notify('已跳过并展示解析（不计入错题与掌握度）')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '读取解析失败')
  } finally {
    revealing.value = false
  }
}

async function submitDrill() {
  const drill = currentDrill.value
  if (!drill || drillSubmitting.value || drillResults[drill.id]) return
  const form = currentDrillForm.value
  const netStr = String(form.network ?? '').trim()
  const bcastStr = String(form.broadcast ?? '').trim()
  const usableStr = String(form.usable ?? '').trim()
  if (!netStr && !bcastStr && !usableStr) {
    notify('请先填写网络地址、广播地址或可用主机数')
    return
  }
  if (usableStr !== '' && !/^\d+$/.test(usableStr)) {
    notify('可用主机数请填写非负整数（如 30）')
    return
  }
  drillSubmitting.value = true
  try {
    const usableVal = usableStr === '' ? null : Number.parseInt(usableStr, 10)
    const res = await api.post<SubnetDrillCheckResult>('/practice/subnet-drill/check', {
      ip: drill.ip,
      prefix: drill.prefix,
      network_address: netStr,
      broadcast_address: bcastStr,
      usable_host_count: usableVal,
      user_key: isTeacherAccount.value ? undefined : currentKey.value || undefined,
      dry_run: isTeacherAccount.value,
    })
    drillResults[drill.id] = res
    if (!isTeacherAccount.value) void loadMyDrillStats()
    notify(
      res.correct
        ? isTeacherAccount.value
          ? '计算完全正确（演示模式不写入记录）'
          : '计算完全正确'
        : res.error_label || '部分字段有偏差，看下方定位',
    )
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '判分失败')
  } finally {
    drillSubmitting.value = false
  }
}

async function revealDrill() {
  const drill = currentDrill.value
  if (!drill || drillRevealing.value || currentDrillLocked.value) return
  drillRevealing.value = true
  try {
    const res = await api.post<SubnetDrillCheckResult>('/practice/subnet-drill/check', {
      ip: drill.ip,
      prefix: drill.prefix,
      network_address: '',
      broadcast_address: '',
      usable_host_count: null,
      dry_run: true,
    })
    drillSkipped[drill.id] = res
    notify('已跳过并展示标准推导（不计入错因统计）')
  } catch (error) {
    notify(error instanceof ApiError ? error.message : '读取推导失败')
  } finally {
    drillRevealing.value = false
  }
}

function next() {
  if (index.value < questions.value.length - 1) index.value += 1
  else finished.value = true
}

function prev() {
  if (index.value > 0) index.value -= 1
}

function jumpToQuestion(targetIndex: number) {
  if (targetIndex < 0 || targetIndex >= questions.value.length) return
  finished.value = false
  index.value = targetIndex
}

function jumpToQuestionById(questionId: string) {
  const idx = questions.value.findIndex((q) => q.id === questionId)
  if (idx >= 0) jumpToQuestion(idx)
}

function nextDrill() {
  if (drillIndex.value < drills.value.length - 1) drillIndex.value += 1
  else drillFinished.value = true
}

function prevDrill() {
  if (drillIndex.value > 0) drillIndex.value -= 1
}

function restart() {
  if (recommended.value) {
    void recommend()
    return
  }
  void start()
}

function optionClass(key: string): string {
  const result = currentResult.value
  const reveal = currentSkipped.value
  const base =
    'flex w-full items-start gap-3 rounded-[14px] border px-4 py-3 text-left text-[12.5px] leading-relaxed transition-colors disabled:cursor-default'
  if (result) {
    if (key === result.expected) return `${base} border-success/55 bg-success/10 text-subink`
    if (key === result.given) return `${base} border-[#E36A6A]/55 bg-[#E36A6A]/10 text-subink`
    return `${base} border-line text-muted opacity-65`
  }
  if (reveal) {
    if (key === reveal.expected) return `${base} border-brand/55 bg-brand-soft/45 text-subink`
    return `${base} border-line text-muted opacity-65`
  }
  if (key === selected.value) return `${base} border-brand bg-brand-soft/45 text-ink`
  return `${base} border-line text-subink hover:border-brand/40 hover:bg-tint-soft`
}

function onKeydown(event: KeyboardEvent) {
  if (preview.value) {
    if (event.key === 'Escape') {
      event.preventDefault()
      preview.value = ''
    }
    return
  }
  if (event.ctrlKey || event.metaKey || event.altKey) return
  if (practiceMode.value !== 'choice') return
  if (finished.value || loading.value || !current.value) return
  const target = event.target as HTMLElement | null
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
  const options = current.value.options
  const digit = Number(event.key)
  if (/^[1-9]$/.test(event.key) && digit >= 1 && digit <= options.length) {
    choose(options[digit - 1].key)
    return
  }
  if (event.key === 'Enter') {
    // 若焦点在按钮或链接上，交给原生点击行为，避免与「上一题」等按钮双重触发
    if (target && (target.tagName === 'BUTTON' || target.tagName === 'A')) return
    event.preventDefault()
    if (currentLocked.value) next()
    else void submit()
  }
}

onMounted(() => {
  void loadChapters().then(() => start())
  if (practiceMode.value === 'subnet') {
    void loadMyDrillStats()
    void startSubnetDrill()
  }
  window.addEventListener('keydown', onKeydown)
})

watch(currentKey, () => {
  // 切换学生时同时清空跨 Tab 的子网计算状态，避免残留前一位学生的答案与判分
  clearSubnetState()
  void start()
  void loadMyDrillStats()
  if (practiceMode.value === 'subnet') {
    void startSubnetDrill()
  }
})

watch(
  () => [route.query.chapter, route.query.concept, route.query.concepts, route.query.questions, route.query.mode],
  () => {
    if (syncingUrl) return
    if (route.query.mode === 'subnet') {
      switchMode('subnet', false)
      return
    }
    practiceMode.value = 'choice'
    chapterId.value = typeof route.query.chapter === 'string' ? route.query.chapter : ''
    conceptId.value = typeof route.query.concept === 'string' ? route.query.concept : ''
    conceptIds.value =
      typeof route.query.concepts === 'string'
        ? route.query.concepts.split(',').map((item) => item.trim()).filter(Boolean)
        : []
    questionIds.value =
      typeof route.query.questions === 'string'
        ? route.query.questions.split(',').map((item) => item.trim()).filter(Boolean)
        : []
    void start()
  },
)

onUnmounted(() => {
  if (toastTimer !== null) window.clearTimeout(toastTimer)
  window.removeEventListener('keydown', onKeydown)
})
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-start justify-between gap-3 sm:gap-4">
      <div class="flex flex-wrap items-center gap-3">
        <h1 class="text-[22px] font-semibold leading-tight tracking-[-0.025em] sm:text-[26px]">练习中心</h1>
        <div class="flex items-center gap-0.5 rounded-full bg-tint p-0.5">
          <button
            class="rounded-full px-3 py-1 text-[11px] transition-colors"
            :class="practiceMode === 'choice' ? 'bg-surface font-medium text-ink shadow-sm' : 'text-muted hover:text-subink'"
            @click="switchMode('choice')"
          >
            选择题练习
          </button>
          <button
            class="flex items-center gap-1 rounded-full px-3 py-1 text-[11px] transition-colors"
            :class="practiceMode === 'subnet' ? 'bg-surface font-medium text-ink shadow-sm' : 'text-muted hover:text-subink'"
            @click="switchMode('subnet')"
          >
            <Calculator :size="11.5" />
            子网计算训练
          </button>
        </div>
      </div>

      <div class="flex items-center gap-2">
        <RouterLink
          to="/wrongbook"
          class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-line-strong hover:text-ink"
        >
          <BookMarked :size="12" />
          错题本
        </RouterLink>
      </div>
    </div>

    <div
      v-if="isTeacherAccount"
      class="mt-3 rounded-2xl border border-brand/25 bg-brand-soft/60 px-4 py-2.5 text-[11.5px] text-brand"
    >
      教师预览模式：可正常试做选择题与子网计算题并查看解析，作答结果仅作演示，不会计入任何学生的正确率、错题本或学情统计。
    </div>

    <!-- ==================== 模式 A：选择题练习 ==================== -->
    <template v-if="practiceMode === 'choice'">
      <div
        class="scroll-x -mx-4 mt-3 flex items-center gap-1.5 overflow-x-auto px-4 pb-0.5 sm:mx-0 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0"
      >
        <span
          v-if="questionIds.length"
          class="inline-flex shrink-0 items-center gap-1 rounded-full bg-[#FBECEC] px-2.5 py-1 text-[10px] text-[#B4552D]"
        >
          错题重做 · {{ questionIds.length }} 题
          <button type="button" aria-label="退出错题重做" @click="clearConceptFilter">
            <X :size="10" />
          </button>
        </span>
        <span
          v-else-if="recommended"
          class="shrink-0 rounded-full bg-[#FFF3E2] px-2.5 py-1 text-[10px] text-[#8A6A32]"
        >
          为你推荐
        </span>
        <span
          v-else-if="conceptId"
          class="inline-flex shrink-0 items-center gap-1 rounded-full bg-brand-soft px-2.5 py-1 text-[10px] text-brand"
        >
          知识点：{{ activeConceptTitle }}
          <button type="button" aria-label="取消知识点筛选" @click="clearConceptFilter">
            <X :size="10" />
          </button>
        </span>
        <span
          v-else-if="conceptIds.length"
          class="inline-flex shrink-0 items-center gap-1 rounded-full bg-brand-soft px-2.5 py-1 text-[10px] text-brand"
        >
          专项 · {{ conceptIds.length }} 个知识点
          <button type="button" aria-label="取消专项筛选" @click="clearConceptFilter">
            <X :size="10" />
          </button>
        </span>
        <button
          class="shrink-0 rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
          :class="
            chapterId === '' && !recommended && !conceptId && !conceptIds.length && !questionIds.length
              ? 'bg-surface text-ink shadow-sm'
              : 'text-muted hover:text-subink'
          "
          @click="selectChapterFilter('')"
        >
          全部章节
        </button>
        <button
          v-for="chapter in chapters"
          :key="chapter.id"
          class="shrink-0 rounded-full px-2.5 py-1 text-[10.5px] transition-colors"
          :class="
            chapterId === chapter.id && !conceptId && !recommended
              ? 'bg-surface text-ink shadow-sm'
              : 'text-muted hover:text-subink'
          "
          @click="selectChapterFilter(chapter.id)"
        >
          {{ chapter.title }}
        </button>
        <button
          class="shrink-0 rounded-full border border-line px-2.5 py-1 text-[10.5px] text-subink transition-colors hover:border-line-strong hover:text-ink"
          @click="recommend"
        >
          为我推荐
        </button>
      </div>

      <section class="surface mt-4 grid grid-cols-2 divide-line md:grid-cols-4 md:divide-x">
        <div class="px-4 py-3 sm:px-5 sm:py-3.5">
          <div class="text-[10px] text-muted">本组题目</div>
          <div class="mt-1 text-[19px] font-semibold leading-none">{{ questions.length }}</div>
        </div>
        <div class="px-4 py-3 sm:px-5 sm:py-3.5">
          <div class="text-[10px] text-muted">已作答</div>
          <div class="mt-1 flex items-baseline gap-1.5">
            <span class="text-[19px] font-semibold leading-none">{{ answeredCount }}</span>
            <span v-if="skippedCount" class="text-[10px] text-muted">跳过 {{ skippedCount }}</span>
          </div>
        </div>
        <div class="border-t border-line px-4 py-3 sm:px-5 sm:py-3.5 md:border-t-0">
          <div class="text-[10px] text-muted">本组正确率</div>
          <div
            class="mt-1 text-[19px] font-semibold leading-none"
            :class="answeredCount ? (accuracy >= 60 ? 'text-success' : 'text-warn') : 'text-muted'"
          >
            {{ answeredCount ? accuracy + '%' : '—' }}
          </div>
        </div>
        <div class="flex items-center justify-between border-t border-line px-4 py-3 sm:px-5 sm:py-3.5 md:border-t-0">
          <div>
            <div class="text-[10px] text-muted">累计作答</div>
            <div class="mt-1 flex items-center gap-2 text-[12px]">
              <span class="font-medium">{{ cumulative?.total ?? 0 }} 题</span>
              <span class="text-muted">正确率 {{ cumulative?.rate ?? 0 }}%</span>
            </div>
          </div>
          <button class="icon-btn" aria-label="重新组卷" @click="restart">
            <RotateCcw :size="13" />
          </button>
        </div>
      </section>

      <div class="mt-4 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <section class="surface flex min-h-[360px] flex-col overflow-hidden sm:min-h-[420px]">
          <header class="flex items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <ListChecks :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">
                {{
                  finished
                    ? '本组结果'
                    : loading
                      ? '正在组卷…'
                      : questions.length
                        ? `第 ${index + 1} / ${questions.length} 题`
                        : '暂无题目'
                }}
              </h2>
              <span
                v-if="current && !finished"
                class="rounded-md bg-tint px-1.5 py-0.5 text-[9.5px] text-muted"
              >
                {{ current.chapter_title }}
              </span>
              <span
                v-if="current && !finished"
                class="rounded-md bg-brand-soft px-1.5 py-0.5 text-[9.5px] text-brand"
              >
                {{ difficultyLabel[current.difficulty] ?? '进阶' }}
              </span>
            </div>
            <span class="hidden text-[10px] text-muted sm:inline">数字键选择 · Enter 提交</span>
          </header>

          <div v-if="loading" class="flex flex-1 items-center justify-center gap-2 text-[12px] text-muted">
            <Loader2 :size="14" class="animate-spin" />
            正在组卷…
          </div>

          <div v-else-if="!questions.length" class="flex flex-1 flex-col items-center justify-center gap-2 text-[12px] text-muted">
            这个章节还没有题目，先做「全部章节」试试。
          </div>

          <div v-else-if="finished" class="flex flex-1 flex-col p-4 sm:p-5">
            <div class="flex flex-wrap items-center gap-4">
              <div class="flex h-16 w-16 items-center justify-center rounded-full border border-line bg-tint-soft">
                <span class="text-[24px] font-semibold leading-none">{{ answeredCount ? accuracy + '%' : '—' }}</span>
              </div>
              <div>
                <p class="text-[14px] font-medium text-ink">
                  本组答对 {{ correctCount }} / {{ answeredCount }} 题
                  <span v-if="skippedCount" class="ml-1 text-[11px] font-normal text-muted">
                    （跳过 {{ skippedCount }} 题未计分）
                  </span>
                </p>
                <p class="mt-1 text-[10.5px] text-muted">{{ resultComment }}</p>
              </div>
            </div>

            <div v-if="wrongList.length" class="mt-5">
              <p class="text-[10.5px] font-medium text-subink">本组错题（{{ wrongList.length }}）</p>
              <ul class="mt-2 flex flex-col gap-2">
                <li
                  v-for="question in wrongList"
                  :key="question.id"
                  class="flex items-center gap-3 rounded-xl border border-line bg-tint-soft px-3 py-2.5"
                >
                  <XCircle :size="13" class="shrink-0 text-[#E36A6A]" />
                  <p class="min-w-0 flex-1 truncate text-[11.5px] text-subink">{{ question.stem }}</p>
                  <RouterLink
                    :to="{ path: '/chat', query: { q: `请解释这道题：${question.stem}` } }"
                    class="shrink-0 text-[10px] text-brand hover:underline"
                  >
                    问助教
                  </RouterLink>
                </li>
              </ul>
            </div>

            <div v-if="skippedList.length" class="mt-4">
              <p class="text-[10.5px] font-medium text-subink">本组跳过的题（{{ skippedList.length }} · 未计入掌握度）</p>
              <ul class="mt-2 flex flex-col gap-2">
                <li
                  v-for="question in skippedList"
                  :key="question.id"
                  class="flex items-center gap-3 rounded-xl border border-brand/20 bg-brand-soft/25 px-3 py-2.5"
                >
                  <Eye :size="13" class="shrink-0 text-brand" />
                  <p class="min-w-0 flex-1 truncate text-[11.5px] text-subink">{{ question.stem }}</p>
                  <span class="shrink-0 font-mono text-[10px] text-brand">答 {{ skipped[question.id]?.expected }}</span>
                </li>
              </ul>
            </div>

            <div class="mt-auto flex flex-wrap items-center gap-2 pt-5">
              <button class="pill-btn h-9 bg-ink text-canvas hover:opacity-90" @click="restart">
                <RotateCcw :size="13" />
                再练一组
              </button>
              <RouterLink
                v-if="conceptId"
                :to="{ path: `/learn/${conceptId}`, query: { from: 'practice' } }"
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-brand/40 hover:text-brand"
              >
                <BookOpen :size="13" />
                回看概念导学
              </RouterLink>
              <RouterLink
                v-if="conceptId || route.query.from === 'learn'"
                to="/path"
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong"
              >
                返回学习计划
                <ArrowRight :size="12" />
              </RouterLink>
              <RouterLink
                to="/progress"
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong"
              >
                看学习报告
                <ArrowRight :size="12" />
              </RouterLink>
              <RouterLink
                to="/chat"
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong"
              >
                去问答追问
                <ArrowRight :size="12" />
              </RouterLink>
            </div>
          </div>

          <div v-else class="flex flex-1 flex-col p-4 sm:p-5">
            <p v-if="recommended && current?.reason" class="mb-2 text-[10.5px] text-brand">
              {{ current.reason }}
            </p>
            <p class="text-[15px] font-medium leading-[1.75] tracking-[-0.01em] text-ink">
              {{ current?.stem }}
            </p>

            <button
              v-if="current?.image_url"
              class="mt-3 block w-full cursor-zoom-in"
              type="button"
              @click="preview = current.image_url ?? ''"
            >
              <img
                :src="current.image_url"
                alt="题目配图：点击放大"
                class="max-h-[280px] w-full rounded-[12px] border border-line bg-surface object-contain"
              />
            </button>

            <div class="mt-4 flex flex-col gap-2">
              <button
                v-for="option in current?.options"
                :key="option.key"
                :class="optionClass(option.key)"
                :disabled="currentLocked"
                @click="choose(option.key)"
              >
                <span
                  class="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border border-line bg-surface text-[9.5px] font-medium"
                  :class="
                    (currentResult && option.key === currentResult.expected) ||
                    (currentSkipped && option.key === currentSkipped.expected)
                      ? 'border-success/50 text-success'
                      : ''
                  "
                >
                  {{ option.key }}
                </span>
                <span class="flex-1">{{ option.text }}</span>
                <CheckCircle2
                  v-if="
                    (currentResult && option.key === currentResult.expected) ||
                    (currentSkipped && option.key === currentSkipped.expected)
                  "
                  :size="14"
                  class="mt-0.5 shrink-0 text-success"
                />
                <XCircle
                  v-else-if="currentResult && option.key === currentResult.given"
                  :size="14"
                  class="mt-0.5 shrink-0 text-[#E36A6A]"
                />
              </button>
            </div>

            <div v-if="currentResult" class="mt-4 rounded-[14px] border border-line bg-tint-soft px-4 py-3">
              <div class="flex items-center justify-between gap-2">
                <div
                  class="flex items-center gap-2 text-[10.5px] font-medium"
                  :class="currentResult.correct ? 'text-success' : 'text-[#E36A6A]'"
                >
                  <component :is="currentResult.correct ? CheckCircle2 : XCircle" :size="13" />
                  {{ currentResult.correct ? '回答正确' : `回答错误，正确答案是 ${currentResult.expected}` }}
                </div>
                <RouterLink
                  v-if="current && !currentResult.correct"
                  :to="{ path: '/chat', query: { q: `请详细解释这道题为什么选 ${currentResult.expected}：${current.stem}` } }"
                  class="flex items-center gap-1 text-[10px] text-brand hover:underline"
                >
                  <CircleHelp :size="11" />
                  问助教
                </RouterLink>
              </div>
              <p class="mt-1.5 text-[11.5px] leading-[1.75] text-subink">{{ currentResult.explanation }}</p>
              <p class="mt-1 text-[10px] text-muted">出处：{{ currentResult.source }}</p>
            </div>

            <div v-else-if="currentSkipped" class="mt-4 rounded-[14px] border border-brand/25 bg-brand-soft/30 px-4 py-3">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-center gap-2 text-[10.5px] font-medium text-brand">
                  <Eye :size="13" />
                  已跳过（不计入掌握度）· 参考答案：{{ currentSkipped.expected }}
                </div>
                <RouterLink
                  v-if="current"
                  :to="{ path: '/chat', query: { q: `这道题我不太确定，请结合原理讲一下：${current.stem}` } }"
                  class="flex items-center gap-1 text-[10px] text-brand hover:underline"
                >
                  <CircleHelp :size="11" />
                  问助教
                </RouterLink>
              </div>
              <p class="mt-1.5 text-[11.5px] leading-[1.75] text-subink">{{ currentSkipped.explanation }}</p>
              <p class="mt-1 text-[10px] text-muted">出处：{{ currentSkipped.source }}</p>
            </div>

            <div class="mt-auto flex flex-wrap items-center gap-2 pt-5">
              <button
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong disabled:opacity-40"
                :disabled="index === 0"
                @click="prev"
              >
                <ChevronLeft :size="13" />
                上一题
              </button>
              <template v-if="!currentLocked">
                <button
                  class="pill-btn h-9 bg-ink text-canvas hover:opacity-90 disabled:opacity-40"
                  :disabled="!selected || submitting"
                  @click="submit"
                >
                  <Loader2 v-if="submitting" :size="13" class="animate-spin" />
                  <Sparkles v-else :size="13" />
                  提交答案
                </button>
                <button
                  class="pill-btn h-9 border border-line bg-surface text-[11px] text-muted hover:border-line-strong hover:text-subink disabled:opacity-40"
                  :disabled="revealing"
                  title="不瞎猜，直接看答案与解析（不污染掌握度）"
                  @click="skipAndReveal"
                >
                  <Eye :size="12" />
                  {{ revealing ? '加载解析…' : '不确定，看解析' }}
                </button>
              </template>
              <button
                v-else
                class="pill-btn h-9 bg-ink text-canvas hover:opacity-90"
                @click="next"
              >
                {{ isLast ? '查看本组结果' : '下一题' }}
                <ChevronRight :size="13" />
              </button>
              <span class="ml-auto text-[10px] text-muted">
                {{ handledCount }} / {{ questions.length }} 已完成
              </span>
            </div>
          </div>
        </section>

        <div class="flex flex-col gap-4">
          <section class="surface p-4">
            <div class="flex items-center justify-between">
              <p class="text-[10.5px] font-medium text-subink">本组进度</p>
              <span class="font-mono text-[10px] text-muted">{{ progress }}%</span>
            </div>
            <div class="mt-2.5 h-1.5 overflow-hidden rounded-full bg-tint">
              <div class="h-full rounded-full bg-brand/70 transition-[width]" :style="{ width: progress + '%' }" />
            </div>
            <div class="mt-3 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[10px] text-muted">
              <span class="flex items-center gap-1">
                <span class="h-1.5 w-1.5 rounded-full bg-success" />
                正确 {{ correctCount }}
              </span>
              <span class="flex items-center gap-1">
                <span class="h-1.5 w-1.5 rounded-full bg-[#E36A6A]" />
                错误 {{ answeredCount - correctCount }}
              </span>
              <span v-if="skippedCount" class="flex items-center gap-1">
                <span class="h-1.5 w-1.5 rounded-full bg-brand/60" />
                跳过 {{ skippedCount }}
              </span>
              <span class="ml-auto">未答 {{ questions.length - handledCount }}</span>
            </div>
            <div v-if="questions.length" class="mt-3 flex flex-wrap gap-1.5 border-t border-line pt-3">
              <button
                v-for="(q, qi) in questions"
                :key="q.id"
                type="button"
                class="grid h-7 w-7 place-items-center rounded-lg border font-mono text-[10.5px] transition-colors"
                :class="
                  !finished && index === qi
                    ? 'border-brand bg-brand-soft font-semibold text-brand'
                    : results[q.id]?.correct
                      ? 'border-success/40 bg-success/10 text-success'
                      : results[q.id]
                        ? 'border-[#E36A6A]/45 bg-[#E36A6A]/10 text-[#E36A6A]'
                        : skipped[q.id]
                          ? 'border-brand/30 bg-brand-soft/45 text-brand'
                          : 'border-line bg-surface text-muted hover:border-line-strong hover:text-ink'
                "
                :title="`跳到第 ${qi + 1} 题`"
                @click="jumpToQuestion(qi)"
              >
                {{ qi + 1 }}
              </button>
            </div>
          </section>

          <section class="surface overflow-hidden">
            <header class="flex items-center justify-between border-b border-line px-4 py-3">
              <h2 class="text-[11.5px] font-medium">本组错题</h2>
              <span class="text-[9.5px] text-muted">{{ wrongList.length }} 道</span>
            </header>
            <div class="p-3">
              <div v-if="!wrongList.length" class="px-1 py-6 text-center text-[10.5px] text-muted">
                还没有错题，继续保持。
              </div>
              <ul v-else class="flex flex-col gap-2">
                <li v-for="(question, order) in wrongList" :key="question.id">
                  <button
                    type="button"
                    class="w-full rounded-xl border border-line bg-tint-soft px-3 py-2.5 text-left transition-colors hover:border-brand/40 hover:bg-surface"
                    @click="jumpToQuestionById(question.id)"
                  >
                    <div class="flex items-center gap-1.5">
                      <span class="font-mono text-[9.5px] text-muted">错 {{ order + 1 }}</span>
                      <span class="truncate text-[9.5px] text-muted">{{ question.chapter_title }}</span>
                      <span class="ml-auto text-[9.5px] text-brand">回看</span>
                    </div>
                    <p class="mt-1 line-clamp-2 text-[10.5px] leading-[1.6] text-subink">{{ question.stem }}</p>
                  </button>
                </li>
              </ul>
              <button
                class="pill-btn mt-3 h-8 w-full justify-center border border-line bg-surface text-[10.5px] text-subink hover:border-line-strong"
                @click="restart"
              >
                <RotateCcw :size="12" />
                换一组题
              </button>
            </div>
          </section>
        </div>
      </div>
    </template>

    <!-- ==================== 模式 B：结构化子网计算训练 ==================== -->
    <template v-else>
      <div class="mt-4 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
        <section class="surface flex min-h-[380px] flex-col overflow-hidden">
          <header class="flex items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <Calculator :size="14" class="text-brand" />
              <h2 class="text-[12.5px] font-medium">
                {{ drillFinished ? '本组子网计算结果' : `第 ${drillIndex + 1} / ${drills.length || 0} 题 · IPv4 子网划分` }}
              </h2>
              <span
                v-if="currentDrill && !drillFinished"
                class="rounded-md bg-brand-soft px-1.5 py-0.5 text-[9.5px] text-brand"
              >
                {{ difficultyLabel[currentDrill.difficulty] ?? '进阶' }}
              </span>
            </div>
            <span class="hidden text-[10px] text-muted sm:inline">确定性工具判分 · 自动定位错因</span>
          </header>

          <div v-if="drillLoading" class="flex flex-1 items-center justify-center gap-2 text-[12px] text-muted">
            <Loader2 :size="14" class="animate-spin" />
            正在生成子网计算题…
          </div>

          <div
            v-else-if="drillError && !drills.length"
            class="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center"
          >
            <p class="text-[12px] text-warn">{{ drillError }}</p>
            <button
              class="pill-btn h-8 border border-line bg-surface px-3.5 text-[11px] text-subink hover:border-line-strong hover:text-ink"
              @click="startSubnetDrill"
            >
              <RotateCcw :size="12" />
              重新加载子网题
            </button>
          </div>

          <div v-else-if="drillFinished" class="flex flex-1 flex-col p-5">
            <div class="flex flex-wrap items-center gap-4">
              <div class="flex h-16 w-16 items-center justify-center rounded-full border border-line bg-tint-soft">
                <span class="text-[24px] font-semibold leading-none">{{ drillAccuracy }}%</span>
              </div>
              <div>
                <p class="text-[14px] font-medium text-ink">
                  本组全部算对 {{ drillCorrectCount }} / {{ drillAnsweredCount }} 题
                  <span v-if="Object.keys(drillSkipped).length" class="ml-1 text-[11px] font-normal text-muted">
                    （跳过 {{ Object.keys(drillSkipped).length }} 题未计分）
                  </span>
                </p>
                <p class="mt-1 text-[11px] text-muted">
                  错因已同步记录到教学分析，可帮助识别块对齐、广播边界或可用主机减 2 的高频失误。
                </p>
              </div>
            </div>

            <div v-if="drillWrongList.length" class="mt-5">
              <p class="text-[11px] font-medium text-subink">本次算错的网段</p>
              <ul class="mt-2 space-y-2">
                <li
                  v-for="item in drillWrongList"
                  :key="item.id"
                  class="flex items-center justify-between gap-3 rounded-xl border border-line bg-tint-soft px-3.5 py-2.5"
                >
                  <div>
                    <span class="font-mono text-[12px] font-medium text-ink">{{ item.cidr }}</span>
                    <p class="mt-0.5 text-[10.5px] text-warn">{{ drillResults[item.id]?.error_label }}</p>
                  </div>
                  <RouterLink
                    :to="{ path: '/chat', query: { q: `计算 ${item.cidr} 的网络地址、广播地址和可用主机范围，并分步讲清楚块对齐。` } }"
                    class="shrink-0 text-[10.5px] text-brand hover:underline"
                  >
                    看助教分步推导
                  </RouterLink>
                </li>
              </ul>
            </div>

            <div class="mt-auto flex flex-wrap gap-2 pt-5">
              <button class="pill-btn h-9 bg-ink text-canvas hover:opacity-90" @click="startSubnetDrill">
                <RotateCcw :size="13" />
                再来一组
              </button>
              <RouterLink
                to="/learn/cidr"
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong"
              >
                回看 CIDR 概念导学
              </RouterLink>
            </div>
          </div>

          <div v-else-if="currentDrill" class="flex flex-1 flex-col p-5">
            <div class="rounded-xl border border-line bg-tint-soft px-4 py-3.5">
              <p class="text-[11px] text-muted">目标地址（常规局域网，排除网络与广播地址）</p>
              <p class="mt-1 font-mono text-[22px] font-semibold tracking-tight text-ink">
                {{ currentDrill.cidr }}
              </p>
              <p class="mt-1 text-[11.5px] text-subink">{{ currentDrill.prompt }}</p>
            </div>

            <div class="mt-4 grid gap-3 sm:grid-cols-3">
              <label class="flex flex-col gap-1 text-[11px] text-subink">
                网络地址
                <input
                  v-model="currentDrillForm.network"
                  type="text"
                  :disabled="currentDrillLocked"
                  placeholder="如 192.168.10.128"
                  class="h-10 rounded-xl border bg-surface px-3 font-mono text-[12.5px] text-ink outline-none transition focus:border-brand/60 disabled:opacity-80"
                  :class="
                    currentDrillResult
                      ? currentDrillResult.fields.network
                        ? 'border-success/60 bg-success/5'
                        : 'border-[#E36A6A]/60 bg-[#E36A6A]/5'
                      : 'border-line'
                  "
                />
                <span
                  v-if="currentDrillResult && !currentDrillResult.fields.network"
                  class="font-mono text-[10px] text-[#E36A6A]"
                >
                  正确：{{ currentDrillResult.expected.network_address }}
                </span>
                <span
                  v-else-if="currentDrillSkipped"
                  class="font-mono text-[10px] text-brand"
                >
                  答案：{{ currentDrillSkipped.expected.network_address }}
                </span>
              </label>

              <label class="flex flex-col gap-1 text-[11px] text-subink">
                广播地址
                <input
                  v-model="currentDrillForm.broadcast"
                  type="text"
                  :disabled="currentDrillLocked"
                  placeholder="如 192.168.10.159"
                  class="h-10 rounded-xl border bg-surface px-3 font-mono text-[12.5px] text-ink outline-none transition focus:border-brand/60 disabled:opacity-80"
                  :class="
                    currentDrillResult
                      ? currentDrillResult.fields.broadcast
                        ? 'border-success/60 bg-success/5'
                        : 'border-[#E36A6A]/60 bg-[#E36A6A]/5'
                      : 'border-line'
                  "
                />
                <span
                  v-if="currentDrillResult && !currentDrillResult.fields.broadcast"
                  class="font-mono text-[10px] text-[#E36A6A]"
                >
                  正确：{{ currentDrillResult.expected.broadcast_address }}
                </span>
                <span
                  v-else-if="currentDrillSkipped"
                  class="font-mono text-[10px] text-brand"
                >
                  答案：{{ currentDrillSkipped.expected.broadcast_address }}
                </span>
              </label>

              <label class="flex flex-col gap-1 text-[11px] text-subink">
                可用主机数
                <input
                  v-model="currentDrillForm.usable"
                  type="text"
                  inputmode="numeric"
                  :disabled="currentDrillLocked"
                  placeholder="如 30"
                  class="h-10 rounded-xl border bg-surface px-3 font-mono text-[12.5px] text-ink outline-none transition focus:border-brand/60 disabled:opacity-80"
                  :class="
                    currentDrillResult
                      ? currentDrillResult.fields.usable
                        ? 'border-success/60 bg-success/5'
                        : 'border-[#E36A6A]/60 bg-[#E36A6A]/5'
                      : 'border-line'
                  "
                  @keydown.enter="submitDrill"
                />
                <span
                  v-if="currentDrillResult && !currentDrillResult.fields.usable"
                  class="font-mono text-[10px] text-[#E36A6A]"
                >
                  正确：{{ currentDrillResult.expected.usable_host_count }}
                </span>
                <span
                  v-else-if="currentDrillSkipped"
                  class="font-mono text-[10px] text-brand"
                >
                  答案：{{ currentDrillSkipped.expected.usable_host_count }}
                </span>
              </label>
            </div>

            <div
              v-if="currentDrillResult || currentDrillSkipped"
              class="mt-4 rounded-[14px] border px-4 py-3"
              :class="currentDrillSkipped ? 'border-brand/25 bg-brand-soft/30' : 'border-line bg-tint-soft'"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div
                  v-if="currentDrillResult"
                  class="flex items-center gap-2 text-[11px] font-medium"
                  :class="currentDrillResult.correct ? 'text-success' : 'text-[#E36A6A]'"
                >
                  <component :is="currentDrillResult.correct ? CheckCircle2 : XCircle" :size="14" />
                  {{ currentDrillResult.correct ? '全部计算正确' : currentDrillResult.error_label || '部分计算有误' }}
                </div>
                <div v-else class="flex items-center gap-2 text-[11px] font-medium text-brand">
                  <Eye :size="14" />
                  已跳过（不计入错因统计）· 标准推导如下
                </div>
                <RouterLink
                  :to="{ path: '/chat', query: { q: `请一步步计算 ${currentDrill.cidr} 的子网划分并解释每一步` } }"
                  class="flex items-center gap-1 text-[10.5px] text-brand hover:underline"
                >
                  <CircleHelp :size="11" />
                  看助教分步推导
                </RouterLink>
              </div>
              <p class="mt-1.5 text-[11.5px] leading-[1.75] text-subink">
                {{ (currentDrillResult || currentDrillSkipped)?.explanation }}
              </p>
              <p class="mt-1 font-mono text-[10px] text-muted">
                掩码 {{ (currentDrillResult || currentDrillSkipped)?.expected.mask }} · 块大小
                {{ (currentDrillResult || currentDrillSkipped)?.expected.block_size }} · 可用范围
                {{ (currentDrillResult || currentDrillSkipped)?.expected.first_host }} –
                {{ (currentDrillResult || currentDrillSkipped)?.expected.last_host }}
              </p>
            </div>

            <div class="mt-auto flex flex-wrap items-center gap-2 pt-5">
              <button
                class="pill-btn h-9 border border-line bg-surface text-subink hover:border-line-strong disabled:opacity-40"
                :disabled="drillIndex === 0"
                @click="prevDrill"
              >
                <ChevronLeft :size="13" />
                上一题
              </button>
              <template v-if="!currentDrillLocked">
                <button
                  class="pill-btn h-9 bg-ink text-canvas hover:opacity-90 disabled:opacity-40"
                  :disabled="drillSubmitting"
                  @click="submitDrill"
                >
                  <Loader2 v-if="drillSubmitting" :size="13" class="animate-spin" />
                  <Sparkles v-else :size="13" />
                  校对答案
                </button>
                <button
                  class="pill-btn h-9 border border-line bg-surface text-[11px] text-muted hover:border-line-strong hover:text-subink disabled:opacity-40"
                  :disabled="drillRevealing"
                  @click="revealDrill"
                >
                  <Eye :size="12" />
                  {{ drillRevealing ? '加载推导…' : '不会，看推导' }}
                </button>
              </template>
              <button
                v-else
                class="pill-btn h-9 bg-ink text-canvas hover:opacity-90"
                @click="nextDrill"
              >
                {{ isLastDrill ? '查看本组结果' : '下一题' }}
                <ChevronRight :size="13" />
              </button>
              <span class="ml-auto text-[10px] text-muted">
                {{ drillDoneCount }} / {{ drills.length }} 已完成
              </span>
            </div>
          </div>
        </section>

        <div class="flex flex-col gap-4">
          <section class="surface p-4">
            <div class="flex items-center justify-between">
              <p class="text-[10.5px] font-medium text-subink">子网训练进度</p>
              <span class="font-mono text-[10px] text-muted">{{ drillProgress }}%</span>
            </div>
            <div class="mt-2.5 h-1.5 overflow-hidden rounded-full bg-tint">
              <div class="h-full rounded-full bg-brand/70 transition-[width]" :style="{ width: drillProgress + '%' }" />
            </div>
            <div class="mt-3 flex items-center gap-4 text-[10px] text-muted">
              <span class="flex items-center gap-1">
                <span class="h-1.5 w-1.5 rounded-full bg-success" />
                全对 {{ drillCorrectCount }}
              </span>
              <span class="flex items-center gap-1">
                <span class="h-1.5 w-1.5 rounded-full bg-[#E36A6A]" />
                有误 {{ drillDoneCount - drillCorrectCount }}
              </span>
              <span class="ml-auto">待算 {{ drills.length - drillDoneCount }}</span>
            </div>
          </section>

          <section class="surface p-4">
            <div class="flex items-center justify-between">
              <h2 class="text-[11.5px] font-medium text-ink">
                {{ isTeacherAccount ? '全班子网错因统计' : '我的子网错因诊断' }}
              </h2>
              <span class="font-mono text-[10px] text-muted">累计 {{ myDrillTotal }} 题</span>
            </div>
            <div v-if="myDrillTotal > 0" class="mt-2.5">
              <p class="text-[10.5px] text-muted">
                累计正确率
                <span class="font-mono font-medium text-ink">
                  {{ Math.round(((myDrillTotal - myDrillWrong) * 100) / myDrillTotal) }}%
                </span>
                （错 {{ myDrillWrong }} 题）
              </p>
              <div v-if="myDrillErrors.length" class="mt-2.5 space-y-2">
                <div v-for="e in myDrillErrors" :key="e.key">
                  <div class="flex items-center justify-between text-[10px]">
                    <span class="text-subink" :title="e.detail">{{ e.label }}</span>
                    <span class="font-mono text-muted">{{ e.pct }}%（{{ e.count }}）</span>
                  </div>
                  <div class="mt-1 h-1 overflow-hidden rounded-full bg-tint">
                    <div class="h-full rounded-full bg-warn/80" :style="{ width: `${e.pct}%` }" />
                  </div>
                </div>
              </div>
              <p v-else class="mt-2 text-[10.5px] text-success">目前全部算对，继续保持！</p>
            </div>
            <p v-else class="mt-2 text-[10.5px] text-muted">
              完成几道子网计算题后，这里会自动归因你的块对齐、广播边界和主机数失误，并同步更新 CIDR/子网掩码掌握度。
            </p>
          </section>

          <section class="surface p-4">
            <h2 class="text-[11.5px] font-medium text-ink">速算提示</h2>
            <ul class="mt-2 list-disc space-y-1.5 pl-4 text-[11px] leading-relaxed text-muted">
              <li>块大小 = <code class="font-mono text-subink">2^(32 - 前缀)</code>（例如 <code class="font-mono text-subink">/27</code> 块大小为 32）。</li>
              <li>网络地址必须是块大小的整数倍，把主机位全部置 0。</li>
              <li>广播地址 = 网络地址 + 块大小 − 1，常规局域网可用主机 = 块大小 − 2。</li>
            </ul>
            <button
              class="pill-btn mt-3 h-8 w-full justify-center border border-line bg-surface text-[10.5px] text-subink hover:border-line-strong"
              @click="startSubnetDrill"
            >
              <RotateCcw :size="12" />
              换一组子网题
            </button>
          </section>
        </div>
      </div>
    </template>

    <div
      v-if="toast"
      class="pointer-events-none fixed bottom-24 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-3.5 py-1.5 text-[11px] text-canvas shadow-lg lg:bottom-8"
    >
      {{ toast }}
    </div>
  </div>

  <div
    v-if="preview"
    class="fixed inset-0 z-[60] flex cursor-zoom-out items-center justify-center bg-black/75 p-6 sm:p-8"
    @click="preview = ''"
  >
    <button
      type="button"
      aria-label="关闭预览"
      class="fixed right-5 top-5 grid h-9 w-9 place-items-center rounded-full bg-white/15 text-white backdrop-blur-sm hover:bg-white/25"
      @click.stop="preview = ''"
    >
      <X :size="18" />
    </button>
    <img
      :src="preview"
      alt="题目配图"
      class="max-h-full max-w-full rounded-[16px] bg-surface shadow-2xl"
      @click.stop
    />
  </div>
</template>
