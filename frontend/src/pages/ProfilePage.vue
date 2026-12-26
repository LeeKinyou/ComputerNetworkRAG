<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  Activity,
  ArrowUpRight,
  CheckCircle2,
  FileText,
  Keyboard,
  LogOut,
  Moon,
  RefreshCw,
  Settings2,
  StickyNote,
  Sun,
  Trash2,
  UserRound,
  XCircle,
} from 'lucide-vue-next'
import { RouterLink, useRouter } from 'vue-router'
import { api, ApiError } from '@/api/client'
import type { LearningPlan, PracticeAttemptRow, StudyNoteDto, WrongBook } from '@/api/client'
import { useAuth } from '@/composables/useAuth'
import { useTheme } from '@/composables/useTheme'
import { useStudent } from '@/composables/useStudent'
import { renderMarkdown } from '@/utils/markdown'

const router = useRouter()
const { current, currentKey } = useStudent()
const { user, authEnabled, isTeacherAccount, logout } = useAuth()
const { isDark, toggle } = useTheme()
const themeLabel = computed(() => (isDark.value ? '深色' : '浅色'))

/** 登录为教师时展示教师本人账号与个人笔记/会话，不冒充学生档案。 */
const profileKey = computed(() =>
  isTeacherAccount.value ? user.value?.user_key || 'teacher' : currentKey.value,
)
const profileName = computed(() =>
  isTeacherAccount.value ? user.value?.display_name || '教师' : current.value.name || '同学',
)
const profileInitial = computed(() =>
  isTeacherAccount.value ? '师' : current.value.initial || profileName.value.slice(0, 1),
)
const profileNote = computed(() =>
  isTeacherAccount.value ? user.value?.note || '任课教师账号' : current.value.note,
)

const plan = ref<LearningPlan | null>(null)
const attempts = ref<PracticeAttemptRow[]>([])
const totalAttempts = ref(0)
const wrongbook = ref<WrongBook | null>(null)
const notes = ref<StudyNoteDto[]>([])
const expandedNoteId = ref('')
const confirmDeleteNoteId = ref('')
const deletingNoteId = ref('')
const noteError = ref('')
const loadError = ref('')
const showAllAttempts = ref(false)
let loadSeq = 0
const sessions = ref<
  { id: string; title: string; last_run?: { question: string; status: string; created_at: string } | null }[]
>([])

async function load() {
  const seq = ++loadSeq
  const key = profileKey.value
  const uq = key ? `user_key=${key}` : ''
  const uqAmp = uq ? `&${uq}` : ''
  const uqMark = uq ? `?${uq}` : ''
  loadError.value = ''

  if (isTeacherAccount.value) {
    const [sRes, nRes] = await Promise.allSettled([
      api.get<{ items: typeof sessions.value }>(`/chat-sessions${uqMark}`),
      api.get<{ items: StudyNoteDto[] }>(`/notes${uqMark}`),
    ])
    if (seq !== loadSeq) return
    plan.value = null
    attempts.value = []
    totalAttempts.value = 0
    wrongbook.value = null
    sessions.value = sRes.status === 'fulfilled' ? sRes.value.items ?? [] : []
    notes.value = nRes.status === 'fulfilled' ? nRes.value.items ?? [] : []
    if (sRes.status === 'rejected' && nRes.status === 'rejected') {
      loadError.value = '个人数据加载失败，请确认服务正常后重试。'
    }
    return
  }

  const [pRes, aRes, sStatRes, wRes, sRes, nRes] = await Promise.allSettled([
    api.get<LearningPlan>(`/learning/next?limit=3${uqAmp}`),
    api.get<{ items: PracticeAttemptRow[] }>(`/practice/attempts?limit=50${uqAmp}`),
    api.get<{ total: number; correct: number; rate: number }>(`/practice/stats${uqMark}`),
    api.get<WrongBook>(`/practice/wrongbook${uqMark}`),
    api.get<{ items: typeof sessions.value }>(`/chat-sessions${uqMark}`),
    api.get<{ items: StudyNoteDto[] }>(`/notes${uqMark}`),
  ])

  if (seq !== loadSeq) return

  plan.value = pRes.status === 'fulfilled' ? pRes.value : null
  attempts.value = aRes.status === 'fulfilled' ? aRes.value.items ?? [] : []
  totalAttempts.value =
    sStatRes.status === 'fulfilled' ? sStatRes.value.total : attempts.value.length
  wrongbook.value = wRes.status === 'fulfilled' ? wRes.value : null
  sessions.value = sRes.status === 'fulfilled' ? sRes.value.items ?? [] : []
  notes.value = nRes.status === 'fulfilled' ? nRes.value.items ?? [] : []

  if (pRes.status === 'rejected' && aRes.status === 'rejected') {
    loadError.value = '个人数据加载失败，请确认服务正常后重试。'
  }
}

async function removeNote(id: string) {
  if (deletingNoteId.value) return
  if (confirmDeleteNoteId.value !== id) {
    confirmDeleteNoteId.value = id
    return
  }
  deletingNoteId.value = id
  confirmDeleteNoteId.value = ''
  noteError.value = ''
  try {
    const q = !authEnabled.value && profileKey.value ? `?user_key=${profileKey.value}` : ''
    await api.del(`/notes/${id}${q}`)
    notes.value = notes.value.filter((item) => item.id !== id)
    if (expandedNoteId.value === id) expandedNoteId.value = ''
  } catch (exc) {
    noteError.value = exc instanceof ApiError ? exc.message : '删除笔记失败，请稍后重试。'
  } finally {
    deletingNoteId.value = ''
  }
}

async function handleLogout() {
  await logout()
  await router.replace('/login')
}

onMounted(load)
watch(profileKey, load)

const filter = ref<'all' | 'correct' | 'wrong'>('all')
const filters = [
  { key: 'all' as const, label: '全部' },
  { key: 'correct' as const, label: '答对' },
  { key: 'wrong' as const, label: '答错' },
]

const chapterTitles = computed(() => {
  const map: Record<string, string> = {}
  for (const chapter of plan.value?.chapters ?? []) map[chapter.chapter_id] = chapter.title
  return map
})

const filtered = computed(() => {
  if (filter.value === 'correct') return attempts.value.filter((a) => a.correct)
  if (filter.value === 'wrong') return attempts.value.filter((a) => !a.correct)
  return attempts.value
})

const visible = computed(() =>
  showAllAttempts.value ? filtered.value : filtered.value.slice(0, 12),
)

watch(filter, () => {
  showAllAttempts.value = false
})

const stats = computed(() => [
  { label: '累计作答', value: totalAttempts.value },
  { label: '已存笔记', value: notes.value.length },
  { label: '覆盖概念', value: plan.value?.summary.covered ?? 0 },
  { label: '待复习', value: wrongbook.value?.unresolved ?? 0 },
])

const identityNote = computed(() =>
  authEnabled.value
    ? '当前账号已登录，学习记录与笔记按个人隔离保存。'
    : '本地演示模式（未启用登录校验），可在顶栏切换学生身份。',
)

const recentSessions = computed(() => sessions.value.filter((item) => item.last_run).slice(0, 4))

function timeLabel(value: string) {
  const d = new Date(value)
  const today = new Date()
  if (d.toDateString() === today.toDateString()) {
    return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
  }
  return `${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

function exportAttempts() {
  const list = filtered.value
  if (!list.length) return
  const header = ['题目', '结果', '章节', '我的答案', '正确答案', '时间']
  const rows = list.map((a) => [
    a.stem,
    a.correct ? '答对' : '答错',
    chapterTitles.value[a.chapter_id] ?? a.chapter_id,
    a.answer,
    a.expected,
    a.created_at,
  ])
  const csv = [header, ...rows]
    .map((row) => row.map((cell) => `"${String(cell).replace(/"/g, '""')}"`).join(','))
    .join('\r\n')
  const blob = new Blob(['\ufeff' + csv], { type: 'text/csv;charset=utf-8' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `${profileName.value}-练习记录.csv`
  link.click()
  URL.revokeObjectURL(link.href)
}
</script>

<template>
  <div class="animate-fade-up page">
    <div>
      <h1 class="text-[26px] font-semibold leading-tight tracking-[-0.025em]">我的</h1>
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

    <div class="mt-6 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[296px_minmax(0,1fr)]">
      <section class="surface p-5">
        <div class="flex items-center gap-3">
          <div
            class="grid h-14 w-14 shrink-0 place-items-center rounded-full bg-gradient-to-br from-[#3d78ff] to-[#2251d6] text-[18px] font-semibold text-white shadow-[0_8px_18px_-8px_rgba(47,107,255,0.6)]"
          >
            {{ profileInitial }}
          </div>
          <div class="min-w-0">
            <p class="text-[16px] font-semibold tracking-tight">{{ profileName }}</p>
            <p class="mt-0.5 text-[11px] text-muted">{{ profileNote }}</p>
          </div>
        </div>

        <div class="mt-5 flex flex-col gap-2.5 border-t border-line pt-4">
          <div class="flex items-start justify-between gap-3 text-[11.5px]">
            <span class="shrink-0 text-muted">课程</span>
            <span class="text-right text-subink">计算机网络</span>
          </div>
          <div v-if="!isTeacherAccount" class="flex items-start justify-between gap-3 text-[11.5px]">
            <span class="shrink-0 text-muted">正确率</span>
            <span class="text-right text-subink">{{ plan?.summary.accuracy ?? 0 }}%</span>
          </div>
          <div class="flex items-start justify-between gap-3 text-[11.5px]">
            <span class="shrink-0 text-muted">角色</span>
            <span class="text-right text-subink">{{ isTeacherAccount ? '任课教师' : '学生' }}</span>
          </div>
        </div>

        <div v-if="!isTeacherAccount" class="mt-4 grid grid-cols-2 gap-2">
          <div v-for="a in stats" :key="a.label" class="rounded-xl bg-tint-soft px-3 py-2.5">
            <div class="text-[9.5px] text-muted">{{ a.label }}</div>
            <div class="mt-1 text-[18px] font-semibold leading-none">{{ a.value }}</div>
          </div>
        </div>
        <div v-else class="mt-4 grid grid-cols-2 gap-2">
          <div class="rounded-xl bg-tint-soft px-3 py-2.5">
            <div class="text-[9.5px] text-muted">个人笔记</div>
            <div class="mt-1 text-[18px] font-semibold leading-none">{{ notes.length }}</div>
          </div>
          <div class="rounded-xl bg-tint-soft px-3 py-2.5">
            <div class="text-[9.5px] text-muted">备课会话</div>
            <div class="mt-1 text-[18px] font-semibold leading-none">{{ recentSessions.length }}</div>
          </div>
        </div>

        <p class="mt-4 text-[10px] leading-relaxed text-muted">
          {{ identityNote }}
        </p>

        <button
          v-if="authEnabled && user"
          type="button"
          class="pill-btn mt-4 h-9 w-full justify-center border border-line bg-surface text-[12px] text-subink hover:border-line-strong hover:text-ink"
          @click="handleLogout"
        >
          <LogOut :size="13" />
          退出登录
        </button>
      </section>

      <div class="flex flex-col gap-4">
        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <StickyNote :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">{{ isTeacherAccount ? '备课笔记' : '我的笔记' }}</h2>
              <span class="rounded-md bg-tint px-1.5 py-0.5 text-[10px] text-muted">{{ notes.length }}</span>
            </div>
            <span class="text-[10px] text-muted">在智能问答中点「存为笔记」会归档到这里</span>
          </header>
          <p v-if="noteError" class="border-b border-line bg-warn/8 px-4 py-2 text-[11px] text-warn sm:px-5">
            {{ noteError }}
          </p>
          <ul v-if="notes.length" class="divide-y divide-line">
            <li v-for="note in notes" :key="note.id" class="px-4 py-3 sm:px-5">
              <div class="flex items-start justify-between gap-3">
                <button
                  class="min-w-0 flex-1 text-left"
                  @click="expandedNoteId = expandedNoteId === note.id ? '' : note.id"
                >
                  <p class="text-[12px] font-medium text-ink">{{ note.title }}</p>
                  <div
                    v-if="expandedNoteId === note.id"
                    class="answer-md mt-2 text-[11.5px] leading-relaxed text-subink"
                    v-html="renderMarkdown(note.content)"
                  />
                  <p v-else class="mt-1 line-clamp-2 text-[11px] leading-relaxed text-muted">
                    {{ note.content.replace(/[#*`>-]/g, ' ').replace(/\s+/g, ' ').trim() }}
                  </p>
                </button>
                <div class="flex shrink-0 items-center gap-2">
                  <span class="font-mono text-[9.5px] text-muted">{{ timeLabel(note.created_at) }}</span>
                  <template v-if="confirmDeleteNoteId === note.id">
                    <button
                      type="button"
                      class="rounded-full bg-[#E36A6A] px-2 py-0.5 text-[10px] font-medium text-white hover:opacity-90"
                      :disabled="deletingNoteId === note.id"
                      @click="removeNote(note.id)"
                    >
                      确认删
                    </button>
                    <button
                      type="button"
                      class="rounded-full border border-line px-2 py-0.5 text-[10px] text-muted hover:text-ink"
                      @click="confirmDeleteNoteId = ''"
                    >
                      取消
                    </button>
                  </template>
                  <button
                    v-else
                    type="button"
                    class="icon-btn h-7 w-7 text-muted hover:text-[#E36A6A]"
                    :disabled="deletingNoteId === note.id"
                    aria-label="删除笔记"
                    @click="removeNote(note.id)"
                  >
                    <Trash2 :size="13" />
                  </button>
                </div>
              </div>
            </li>
          </ul>
          <div v-else class="px-5 py-7 text-center text-[11px] text-muted">
            还没有保存的笔记，在智能问答里点「存为笔记」即可收藏重点。
          </div>
        </section>

        <section v-if="!isTeacherAccount" class="surface overflow-hidden">
          <header class="flex flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-3 sm:px-5 sm:py-3.5">
            <div class="flex items-center gap-2">
              <FileText :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">练习记录</h2>
              <span class="rounded-md bg-tint px-1.5 py-0.5 text-[10px] text-muted">{{ filtered.length }}</span>
              <span v-if="!showAllAttempts && filtered.length > visible.length" class="text-[9.5px] text-muted">
                显示前 {{ visible.length }} 条
              </span>
            </div>
            <div class="flex items-center gap-0.5 rounded-full bg-tint p-0.5">
              <button
                v-for="f in filters"
                :key="f.key"
                class="rounded-full px-2 py-1 text-[9.5px] transition-colors"
                :class="filter === f.key ? 'bg-surface text-ink shadow-sm' : 'text-muted'"
                @click="filter = f.key"
              >
                {{ f.label }}
              </button>
            </div>
          </header>

          <div class="hidden grid-cols-[1fr_64px_88px_72px] gap-3 border-b border-line px-4 py-2 text-[9.5px] text-muted sm:px-5 md:grid">
            <span>题目</span>
            <span>结果</span>
            <span>章节</span>
            <span>时间</span>
          </div>

          <ul v-if="visible.length">
            <li
              v-for="a in visible"
              :key="a.attempt_id"
              class="grid grid-cols-1 items-center gap-2 border-b border-line px-4 py-3 transition-colors last:border-b-0 hover:bg-tint-soft sm:px-5 md:grid-cols-[1fr_64px_88px_72px] md:gap-3"
            >
              <div class="min-w-0">
                <p class="truncate text-[12px] text-subink">{{ a.stem }}</p>
                <p class="mt-0.5 text-[9.5px] text-muted">我的答案 {{ a.answer }} · 正确答案 {{ a.expected }}</p>
              </div>
              <span class="flex items-center gap-1 text-[10px]" :class="a.correct ? 'text-success' : 'text-warn'">
                <CheckCircle2 v-if="a.correct" :size="11" />
                <XCircle v-else :size="11" />
                {{ a.correct ? '答对' : '答错' }}
              </span>
              <span class="truncate text-[10px] text-muted">{{ chapterTitles[a.chapter_id] ?? a.chapter_id }}</span>
              <span class="font-mono text-[9.5px] text-muted">{{ timeLabel(a.created_at) }}</span>
            </li>
          </ul>
          <div v-else class="px-5 py-8 text-center text-[11px] text-muted">
            当前筛选下没有记录
          </div>
          <div
            v-if="filtered.length > 12"
            class="border-t border-line px-4 py-2.5 text-center"
          >
            <button
              type="button"
              class="text-[11px] text-brand hover:underline"
              @click="showAllAttempts = !showAllAttempts"
            >
              {{ showAllAttempts ? '收起记录' : `展开全部（共 ${filtered.length} 条）` }}
            </button>
          </div>
        </section>

        <div class="grid gap-4 lg:grid-cols-2">
          <section class="surface overflow-hidden">
            <header class="flex items-center justify-between border-b border-line px-4 py-3">
              <div class="flex items-center gap-2">
                <Activity :size="13" class="text-muted" />
                <h2 class="text-[11.5px] font-medium">{{ isTeacherAccount ? '最近备课问答' : '最近问答' }}</h2>
              </div>
              <span class="text-[9.5px] text-muted">{{ recentSessions.length }} 个会话</span>
            </header>
            <ul v-if="recentSessions.length" class="p-2">
              <li v-for="s in recentSessions" :key="s.id">
                <RouterLink
                  :to="{ path: '/chat', query: { session: s.id } }"
                  class="flex items-start gap-2.5 rounded-lg px-2.5 py-2 transition-colors hover:bg-tint-soft"
                >
                  <span class="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-brand/70" />
                  <div class="min-w-0 flex-1">
                    <p class="truncate text-[11px] text-subink">{{ s.title }}</p>
                    <p class="mt-0.5 truncate text-[9.5px] text-muted">{{ s.last_run?.question }}</p>
                  </div>
                  <span class="shrink-0 font-mono text-[9px] text-muted">
                    {{ s.last_run ? timeLabel(s.last_run.created_at) : '' }}
                  </span>
                </RouterLink>
              </li>
            </ul>
            <div v-else class="px-4 py-6 text-center text-[10.5px] text-muted">还没有问答记录</div>
          </section>

          <section class="surface p-4">
            <div class="flex items-center gap-2">
              <Settings2 :size="13" class="text-muted" />
              <h2 class="text-[11.5px] font-medium">偏好</h2>
            </div>

            <div class="mt-3 flex flex-col divide-y divide-line">
              <div class="flex items-center justify-between py-2.5">
                <div>
                  <p class="text-[11px] text-subink">界面主题</p>
                  <p class="mt-0.5 text-[9.5px] text-muted">当前为{{ themeLabel }}模式，即时生效</p>
                </div>
                <button
                  class="pill-btn h-8 border border-line bg-surface px-2.5 text-[10px] text-subink hover:border-line-strong"
                  @click="toggle"
                >
                  <Sun v-if="isDark" :size="12" />
                  <Moon v-else :size="12" />
                  切换
                </button>
              </div>

              <div class="flex items-center justify-between py-2.5">
                <div>
                  <p class="flex items-center gap-1.5 text-[11px] text-subink">
                    <Keyboard :size="11" class="text-muted" />
                    快捷搜索知识点
                  </p>
                  <p class="mt-0.5 text-[9.5px] text-muted">任意页面按下快速定位知识图谱</p>
                </div>
                <kbd class="rounded-md border border-line bg-tint px-1.5 py-0.5 font-mono text-[9.5px] text-subink">
                  Ctrl / ⌘ K
                </kbd>
              </div>
            </div>
          </section>
        </div>

        <div class="flex items-center justify-between text-[9.5px] text-muted">
          <span class="flex items-center gap-1.5">
            <UserRound :size="11" />
            {{ authEnabled ? '已启用登录鉴权，仅展示本人记录' : '本地演示模式，未启用登录校验' }}
          </span>
          <button
            v-if="!isTeacherAccount"
            type="button"
            class="flex items-center gap-1 text-brand hover:underline disabled:cursor-not-allowed disabled:text-muted disabled:no-underline"
            :disabled="!filtered.length"
            @click="exportAttempts"
          >
            导出当前练习记录（{{ filtered.length }} 条）
            <ArrowUpRight :size="10" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
