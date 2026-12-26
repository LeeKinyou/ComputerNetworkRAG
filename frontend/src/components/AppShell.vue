<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import {
  BarChart3,
  BookMarked,
  BookOpen,
  Bot,
  ChevronDown,
  ClipboardList,
  HelpCircle,
  LayoutDashboard,
  LayoutGrid,
  LogOut,
  Monitor,
  Moon,
  PenLine,
  Route as RouteIcon,
  Search,
  Sparkles,
  Sun,
  TrendingUp,
  UserRound,
  Waypoints,
  X,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import { useAuth } from '@/composables/useAuth'
import { useTheme } from '@/composables/useTheme'
import { useStudent } from '@/composables/useStudent'

const route = useRoute()
const router = useRouter()
const { currentKey, current, students, setStudent } = useStudent()
const { user, authEnabled, isTeacher, isTeacherAccount, logout } = useAuth()

/** 教师视角下仅在支持按学生只读预览的页面展示学生切换器，避免在学情/作业/问答等页造成身份错觉。 */
const PREVIEWABLE_ROUTES = new Set(['overview', 'path', 'graph', 'learn', 'wrongbook', 'progress'])
const showStudentSwitcher = computed(() => {
  if (!students.value.length) return false
  if (!authEnabled.value) return true
  if (isTeacherAccount.value) return PREVIEWABLE_ROUTES.has(String(route.name))
  return false
})
const teacherDisplayName = computed(() => user.value?.display_name || '教师')

function onStudentChange(event: Event) {
  setStudent((event.target as HTMLSelectElement).value)
}

async function onLogout() {
  drawerOpen.value = false
  await logout()
  await router.replace({ path: '/login' })
}
const { isDark, toggle } = useTheme()

const navGroups = computed(() => {
  if (isTeacherAccount.value) {
    return [
      {
        title: '教学管理',
        items: [
          { to: '/insights', label: '学情分析', icon: BarChart3 },
          { to: '/screen', label: '教师看板', icon: Monitor },
          { to: '/assignments', label: '作业批改', icon: ClipboardList },
          { to: '/documents', label: '知识库', icon: BookOpen },
        ],
      },
      {
        title: '课程工具',
        items: [
          { to: '/chat', label: '智能问答', icon: Bot },
          { to: '/graph', label: '知识图谱', icon: Waypoints },
          { to: '/practice', label: '题库预览', icon: PenLine },
        ],
      },
      {
        title: '学生视角预览',
        items: [
          { to: '/', label: '学生工作台', icon: LayoutDashboard },
          { to: '/path', label: '学习计划', icon: RouteIcon },
          { to: '/wrongbook', label: '错题本', icon: BookMarked },
          { to: '/progress', label: '学习报告', icon: TrendingUp },
          { to: '/profile', label: '我的', icon: UserRound },
        ],
      },
    ]
  }
  const mainGroup = {
    title: '学习主线',
    items: [
      { to: '/', label: '工作台', icon: LayoutDashboard },
      { to: '/chat', label: '智能问答', icon: Bot },
      { to: '/assignments', label: '作业', icon: ClipboardList },
      { to: '/practice', label: '练习中心', icon: PenLine },
      { to: '/graph', label: '知识图谱', icon: Waypoints },
      { to: '/documents', label: '知识库', icon: BookOpen },
    ],
  }
  const archiveGroup = {
    title: '计划与复盘',
    items: [
      { to: '/path', label: '学习计划', icon: RouteIcon },
      { to: '/wrongbook', label: '错题本', icon: BookMarked },
      { to: '/progress', label: '学习报告', icon: TrendingUp },
      { to: '/profile', label: '我的', icon: UserRound },
    ],
  }
  const groups = [mainGroup, archiveGroup]
  if (isTeacher.value) {
    groups.push({
      title: '教师视图',
      items: [
        { to: '/insights', label: '学情分析', icon: BarChart3 },
        { to: '/screen', label: '教师看板', icon: Monitor },
      ],
    })
  }
  return groups
})

/** 手机底部标签栏：按角色区分高频入口，其余收进底部右侧「更多」抽屉，去掉顶栏重复汉堡键。 */
const tabs = computed(() =>
  isTeacherAccount.value
    ? [
        { to: '/insights', label: '学情', icon: BarChart3 },
        { to: '/assignments', label: '作业', icon: ClipboardList },
        { to: '/documents', label: '知识库', icon: BookOpen },
        { to: '/screen', label: '看板', icon: Monitor },
      ]
    : [
        { to: '/', label: '工作台', icon: LayoutDashboard },
        { to: '/chat', label: '问答', icon: Bot },
        { to: '/assignments', label: '作业', icon: ClipboardList },
        { to: '/practice', label: '练习', icon: PenLine },
      ],
)

const labels: Record<string, string> = {
  overview: '工作台',
  chat: '智能问答',
  assignments: '作业',
  practice: '练习中心',
  graph: '知识图谱',
  learn: '概念导学',
  path: '学习计划',
  documents: '知识库',
  wrongbook: '错题本',
  progress: '学习报告',
  insights: '学情分析',
  profile: '我的',
}

const currentLabel = computed(() => labels[String(route.name)] ?? '工作台')
const isActive = (to: string) => (to === '/' ? route.path === '/' : route.path.startsWith(to))

function navClass(to: string, size: 'desktop' | 'drawer') {
  const active = isActive(to)
  const base =
    size === 'drawer'
      ? 'flex items-center gap-3 rounded-xl px-3 py-2.5 text-[13.5px] transition-colors'
      : 'flex items-center gap-2.5 rounded-xl px-3 py-2 text-[13px] transition-all duration-200'
  return [
    base,
    active
      ? 'bg-surface font-medium text-ink shadow-[0_1px_2px_rgba(16,24,40,0.04)]'
      : 'text-subink/85 hover:bg-tint hover:text-ink',
  ]
}

/** 手机抽屉导航：从左侧滑出，承载桌面侧栏里的全部入口。 */
const drawerOpen = ref(false)
const mainScrollRef = ref<HTMLElement | null>(null)
watch(
  () => route.fullPath,
  () => (drawerOpen.value = false),
)
watch(
  () => route.path,
  () => {
    mainScrollRef.value?.scrollTo({ top: 0 })
  },
)

interface ConceptHit {
  id: string
  name: string
  desc: string
  chapter: string
}

const paletteOpen = ref(false)
const paletteLoading = ref(false)
const helpOpen = ref(false)
const keyword = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const concepts = ref<ConceptHit[]>([])
const isMac =
  typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || navigator.userAgent)
const shortcutHint = isMac ? '⌘ K' : 'Ctrl K'

async function ensureConcepts(force = false) {
  if (concepts.value.length && !force) return
  paletteLoading.value = true
  try {
    const graph = await api.get<{
      nodes: { id: string; name: string; desc?: string; chapter_id?: string }[]
      chapters: { id: string; title: string }[]
    }>('/courses/course_cn/graph')
    const titles: Record<string, string> = {}
    for (const chapter of graph.chapters ?? []) titles[chapter.id] = chapter.title
    concepts.value = (graph.nodes ?? []).map((node) => ({
      id: node.id,
      name: node.name,
      desc: node.desc ?? '',
      chapter: titles[node.chapter_id ?? ''] ?? '',
    }))
  } catch {
    if (!concepts.value.length) concepts.value = []
  } finally {
    paletteLoading.value = false
  }
}

const hits = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  if (!q) return concepts.value.slice(0, 6)
  return concepts.value
    .filter((item) => item.name.toLowerCase().includes(q) || item.desc.toLowerCase().includes(q))
    .slice(0, 8)
})

watch(keyword, () => (activeIndex.value = 0))

async function openPalette() {
  drawerOpen.value = false
  helpOpen.value = false
  paletteOpen.value = true
  keyword.value = ''
  activeIndex.value = 0
  void ensureConcepts(true)
  await nextTick()
  inputRef.value?.focus()
}

function closePalette() {
  paletteOpen.value = false
}

function goConcept(hit: ConceptHit) {
  closePalette()
  router.push({ path: '/graph', query: { focus: hit.id } })
}

function onPaletteKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    closePalette()
    return
  }
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = hits.value.length ? Math.min(activeIndex.value + 1, hits.value.length - 1) : 0
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = Math.max(activeIndex.value - 1, 0)
  } else if (event.key === 'Enter' && hits.value[activeIndex.value]) {
    event.preventDefault()
    goConcept(hits.value[activeIndex.value])
  }
}

// Ctrl/⌘ + K 唤出搜索；Esc 关闭搜索弹窗、帮助弹窗或抽屉
function onGlobalKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape') {
    if (paletteOpen.value) closePalette()
    else if (helpOpen.value) helpOpen.value = false
    else if (drawerOpen.value) drawerOpen.value = false
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    if (paletteOpen.value) closePalette()
    else void openPalette()
  }
}

// 左下角服务健康状态：面向师生展示简洁状态，不暴露底层数据库运维术语
const serviceHealthy = ref<boolean | null>(null)
const serviceStatusText = computed(() => {
  if (serviceHealthy.value === true) return '服务运行正常'
  if (serviceHealthy.value === false) return '服务连接异常'
  return '连接检测中…'
})
async function loadHealth() {
  try {
    const health = await api.get<{ status?: string }>('/health')
    serviceHealthy.value = health.status === 'ok'
  } catch {
    serviceHealthy.value = false
  }
}

onMounted(() => {
  window.addEventListener('keydown', onGlobalKeydown)
  void loadHealth()
})
onUnmounted(() => window.removeEventListener('keydown', onGlobalKeydown))
</script>

<template>
  <div class="flex h-full min-h-0 flex-col lg:flex-row">
    <aside class="hidden w-[236px] shrink-0 flex-col border-r border-line bg-shell lg:flex">
      <div class="flex h-14 items-center gap-2.5 px-4">
        <div
          class="grid h-8 w-8 place-items-center rounded-[10px] bg-gradient-to-br from-[#3d78ff] to-[#2251d6] text-white shadow-[0_5px_14px_-4px_rgba(47,107,255,0.55)]"
        >
          <Sparkles :size="16" />
        </div>
        <div class="leading-tight">
          <div class="text-[12.5px] font-semibold tracking-tight">智网系统</div>
          <div class="text-[11px] text-muted">智能助教工作台</div>
        </div>
      </div>

      <nav class="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto p-2.5">
        <template v-for="(group, gi) in navGroups" :key="gi">
          <div
            v-if="group.title"
            :class="gi === 0 ? 'px-1 pb-1 pt-1' : 'mt-2 border-t border-line px-1 pb-1 pt-3'"
          >
            <p class="px-2 text-[10px] tracking-[0.06em] text-muted">{{ group.title }}</p>
          </div>
          <RouterLink
            v-for="item in group.items"
            :key="item.to"
            :to="item.to"
            :class="navClass(item.to, 'desktop')"
          >
            <component
              :is="item.icon"
              :size="16"
              :stroke-width="1.8"
              :class="isActive(item.to) ? 'text-brand' : ''"
            />
            {{ item.label }}
          </RouterLink>
        </template>
      </nav>

      <div class="mt-auto px-4 py-3">
        <div class="flex items-center gap-1.5 text-[10.5px] text-muted">
          <span
            class="h-1.5 w-1.5 rounded-full"
            :class="serviceHealthy === false ? 'bg-warn' : 'bg-success'"
          />
          {{ serviceStatusText }}
        </div>
      </div>
    </aside>

    <main class="flex min-h-0 min-w-0 flex-1 flex-col">
      <header
        class="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-line bg-surface/65 px-3 backdrop-blur-xl sm:px-6"
      >
        <div class="flex min-w-0 items-center gap-2 text-[12.5px] text-muted">
          <span class="hidden sm:inline">计算机网络</span>
          <span class="hidden text-line-strong sm:inline">/</span>
          <span class="truncate font-medium text-ink">{{ currentLabel }}</span>
        </div>

        <div class="flex shrink-0 items-center gap-1 sm:gap-1.5">
          <button
            class="flex h-8 items-center gap-2 rounded-full bg-tint px-2.5 text-[12px] text-muted transition-colors hover:bg-tint-strong hover:text-subink sm:px-3"
            aria-label="搜索知识点"
            @click="openPalette"
          >
            <Search :size="13.5" />
            <span class="hidden sm:inline">搜索知识点</span>
            <kbd class="hidden rounded-md bg-surface px-1.5 py-0.5 text-[10px] text-muted lg:inline">{{ shortcutHint }}</kbd>
          </button>
          <button
            class="icon-btn hidden sm:inline-flex"
            :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
            @click="toggle"
          >
            <Sun v-if="isDark" :size="16" />
            <Moon v-else :size="16" />
          </button>
          <button
            class="icon-btn hidden sm:inline-flex"
            aria-label="使用帮助"
            title="使用帮助与快捷键"
            @click="helpOpen = true"
          >
            <HelpCircle :size="16" />
          </button>
          <label
            v-if="showStudentSwitcher"
            class="flex h-7 min-w-0 items-center gap-1.5 rounded-full pl-1.5 pr-1.5 sm:ml-1"
            :class="isTeacherAccount ? 'border border-warn/30 bg-warn/10' : 'bg-brand-soft'"
            :title="isTeacherAccount ? '当前为只读预览学生视角，不会修改该生记录' : current.note"
          >
            <span
              class="hidden text-[10px] font-medium sm:inline"
              :class="isTeacherAccount ? 'text-warn' : 'text-brand'"
            >
              {{ isTeacherAccount ? '预览' : '' }}
            </span>
            <span
              v-if="!isTeacherAccount"
              class="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-brand text-[10px] font-semibold text-white"
            >
              {{ current.initial }}
            </span>
            <select
              :value="currentKey"
              aria-label="切换当前学生"
              class="h-7 max-w-[104px] cursor-pointer appearance-none truncate bg-transparent pr-3.5 text-[11px] font-semibold outline-none sm:max-w-none"
              :class="isTeacherAccount ? 'text-warn' : 'text-brand'"
              @change="onStudentChange"
            >
              <option v-for="s in students" :key="s.key" :value="s.key">{{ s.name }}</option>
            </select>
            <ChevronDown
              :size="11"
              class="pointer-events-none -ml-3.5 shrink-0"
              :class="isTeacherAccount ? 'text-warn' : 'text-brand'"
            />
          </label>
          <span
            v-if="isTeacherAccount"
            class="ml-1 flex h-7 shrink-0 items-center gap-1.5 rounded-full bg-brand-soft pl-1 pr-2.5"
            title="当前登录账号：教师"
          >
            <span class="grid h-5 w-5 place-items-center rounded-full bg-brand text-[10px] font-semibold text-white">
              师
            </span>
            <span class="hidden text-[11px] font-semibold text-brand sm:inline">{{ teacherDisplayName }}</span>
          </span>
          <span
            v-else-if="!showStudentSwitcher && current.name"
            class="ml-1 flex h-7 shrink-0 items-center gap-1.5 rounded-full bg-brand-soft pl-1 pr-2.5"
            :title="current.note"
          >
            <span class="grid h-5 w-5 place-items-center rounded-full bg-brand text-[10px] font-semibold text-white">
              {{ current.initial }}
            </span>
            <span class="text-[11px] font-semibold text-brand">{{ current.name }}</span>
          </span>
          <button
            v-if="authEnabled && user"
            class="icon-btn hidden sm:inline-flex"
            aria-label="退出登录"
            title="退出登录"
            @click="onLogout"
          >
            <LogOut :size="16" />
          </button>
        </div>
      </header>

      <div ref="mainScrollRef" class="min-h-0 flex-1 overflow-y-auto">
        <slot />
      </div>
    </main>

    <!-- 手机底部标签栏：随布局占位，不遮挡内容与问答输入框 -->
    <nav class="safe-bottom shrink-0 border-t border-line bg-surface/95 backdrop-blur-xl lg:hidden">
      <div class="flex items-stretch">
        <RouterLink
          v-for="tab in tabs"
          :key="tab.to"
          :to="tab.to"
          class="flex flex-1 flex-col items-center justify-center gap-1 py-1.5 transition-colors"
          :class="isActive(tab.to) ? 'text-brand' : 'text-muted'"
        >
          <component :is="tab.icon" :size="19" :stroke-width="isActive(tab.to) ? 2.1 : 1.8" />
          <span class="text-[10.5px] leading-none">{{ tab.label }}</span>
        </RouterLink>
        <button
          class="flex flex-1 flex-col items-center justify-center gap-1 py-1.5 text-muted transition-colors"
          aria-label="全部功能"
          @click="drawerOpen = true"
        >
          <LayoutGrid :size="19" :stroke-width="1.8" />
          <span class="text-[10.5px] leading-none">更多</span>
        </button>
      </div>
    </nav>

    <!-- 手机抽屉：完整导航 + 主题 / 身份 / 退出 -->
    <div
      v-if="drawerOpen"
      class="fixed inset-0 z-50 lg:hidden"
      role="dialog"
      aria-label="导航"
    >
      <div class="absolute inset-0 bg-ink/30 backdrop-blur-[2px]" @click="drawerOpen = false" />
      <aside
        class="absolute inset-y-0 left-0 flex w-[82%] max-w-[320px] flex-col border-r border-line bg-shell shadow-[0_0_40px_rgba(16,24,40,0.25)]"
      >
        <div class="flex items-center justify-between px-4 pb-2 pt-4">
          <div class="flex items-center gap-2.5">
            <div
              class="grid h-8 w-8 place-items-center rounded-[10px] bg-gradient-to-br from-[#3d78ff] to-[#2251d6] text-white shadow-[0_5px_14px_-4px_rgba(47,107,255,0.55)]"
            >
              <Sparkles :size="16" />
            </div>
            <div class="leading-tight">
              <div class="text-[12.5px] font-semibold tracking-tight">智网系统</div>
              <div class="text-[11px] text-muted">智能助教工作台</div>
            </div>
          </div>
          <button class="icon-btn" aria-label="关闭导航" @click="drawerOpen = false">
            <X :size="16" />
          </button>
        </div>

        <nav class="flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-2.5 pb-3">
          <template v-for="(group, gi) in navGroups" :key="gi">
            <div v-if="group.title" class="mt-2 border-t border-line px-1 pb-1 pt-3">
              <p class="px-3 text-[9.5px] tracking-[0.08em] text-muted">{{ group.title }}</p>
            </div>
            <RouterLink
              v-for="item in group.items"
              :key="item.to"
              :to="item.to"
              :class="navClass(item.to, 'drawer')"
              @click="drawerOpen = false"
            >
              <component
                :is="item.icon"
                :size="17"
                :stroke-width="1.8"
                :class="isActive(item.to) ? 'text-brand' : ''"
              />
              {{ item.label }}
            </RouterLink>
          </template>
        </nav>

        <div class="safe-bottom shrink-0 space-y-1 border-t border-line px-3 py-3">
          <div class="flex items-center justify-between rounded-xl px-2 py-1.5">
            <div class="flex items-center gap-2 text-[12.5px] text-subink">
              <Sun v-if="isDark" :size="15" class="text-muted" />
              <Moon v-else :size="15" class="text-muted" />
              {{ isDark ? '切到浅色模式' : '切到深色模式' }}
            </div>
            <button
              class="flex h-7 w-11 items-center rounded-full px-1 transition-colors"
              :class="isDark ? 'justify-end bg-brand' : 'justify-start bg-line-strong'"
              :aria-label="isDark ? '切换到浅色模式' : '切换到深色模式'"
              @click="toggle"
            >
              <span class="h-5 w-5 rounded-full bg-surface shadow-sm" />
            </button>
          </div>

          <label
            v-if="showStudentSwitcher"
            class="flex items-center justify-between rounded-xl px-2 py-1.5"
          >
            <span class="text-[12.5px] text-subink">{{ isTeacherAccount ? '只读预览学生' : '当前学生' }}</span>
            <span
              class="flex h-7 items-center gap-1.5 rounded-full pl-2 pr-1.5"
              :class="isTeacherAccount ? 'bg-warn/10' : 'bg-brand-soft'"
            >
              <select
                :value="currentKey"
                class="h-7 cursor-pointer appearance-none bg-transparent pr-3 text-[11.5px] font-semibold outline-none"
                :class="isTeacherAccount ? 'text-warn' : 'text-brand'"
                aria-label="切换当前学生"
                @change="onStudentChange"
              >
                <option v-for="s in students" :key="s.key" :value="s.key">{{ s.name }}</option>
              </select>
              <ChevronDown
                :size="11"
                class="pointer-events-none -ml-3.5"
                :class="isTeacherAccount ? 'text-warn' : 'text-brand'"
              />
            </span>
          </label>

          <button
            class="flex w-full items-center gap-2 rounded-xl px-2 py-2 text-[12.5px] text-subink transition-colors hover:bg-tint"
            @click="
              drawerOpen = false;
              helpOpen = true
            "
          >
            <HelpCircle :size="15" class="text-muted" />
            使用帮助与快捷键
          </button>

          <button
            v-if="authEnabled && user"
            class="flex w-full items-center gap-2 rounded-xl px-2 py-2 text-[12.5px] text-subink transition-colors hover:bg-tint"
            @click="onLogout"
          >
            <LogOut :size="15" class="text-muted" />
            退出登录
          </button>

          <div class="flex items-center gap-1.5 px-2 pt-1 text-[10.5px] text-muted">
            <span
              class="h-1.5 w-1.5 rounded-full"
              :class="serviceHealthy === false ? 'bg-warn' : 'bg-success'"
            />
            {{ serviceStatusText }}
          </div>
        </div>
      </aside>
    </div>

    <div
      v-if="helpOpen"
      class="fixed inset-0 z-50 flex items-center justify-center bg-ink/25 px-4 backdrop-blur-[2px]"
      role="dialog"
      aria-label="使用帮助"
      @click.self="helpOpen = false"
    >
      <div class="w-full max-w-[460px] overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_24px_60px_-18px_rgba(16,24,40,0.35)]">
        <div class="flex items-center justify-between border-b border-line px-5 py-3.5">
          <span class="text-[13.5px] font-semibold text-ink">使用帮助与快捷键</span>
          <button class="icon-btn h-7 w-7" aria-label="关闭帮助" @click="helpOpen = false">
            <X :size="15" />
          </button>
        </div>
        <div class="space-y-4 px-5 py-4 text-[12px] leading-relaxed text-subink">
          <div>
            <p class="font-medium text-ink">常用流程</p>
            <ul class="mt-1.5 list-disc space-y-1 pl-4 text-[11.5px] text-muted">
              <li><strong class="font-medium text-subink">智能问答</strong>：每个任务支持多轮追问（如子网换前缀重算），回答可「存为笔记」到「我的」并点击来源定位原文。</li>
              <li><strong class="font-medium text-subink">练习与错题</strong>：答错题目自动进入错题本，重做答对后自动移出，并实时更新图谱掌握度。</li>
              <li><strong class="font-medium text-subink">作业批改</strong>：支持文字与拍照作答，教师可在作业页复核改分。</li>
            </ul>
          </div>
          <div>
            <p class="font-medium text-ink">快捷键</p>
            <div class="mt-1.5 space-y-1.5 text-[11.5px]">
              <div class="flex items-center justify-between">
                <span class="text-muted">全局搜索知识点并跳转图谱</span>
                <kbd class="rounded-md border border-line bg-tint px-1.5 py-0.5 font-mono text-[10px] text-subink">{{ shortcutHint }}</kbd>
              </div>
              <div class="flex items-center justify-between">
                <span class="text-muted">智能问答发送 / 换行</span>
                <kbd class="rounded-md border border-line bg-tint px-1.5 py-0.5 font-mono text-[10px] text-subink">Enter / Shift+Enter</kbd>
              </div>
              <div class="flex items-center justify-between">
                <span class="text-muted">练习中心快捷选题与提交</span>
                <kbd class="rounded-md border border-line bg-tint px-1.5 py-0.5 font-mono text-[10px] text-subink">1–4 · Enter</kbd>
              </div>
            </div>
          </div>
          <div class="flex items-center justify-between border-t border-line pt-3 text-[10.5px] text-muted">
            <span>服务状态</span>
            <span class="text-subink">{{ serviceStatusText }}</span>
          </div>
        </div>
      </div>
    </div>

    <div
      v-if="paletteOpen"
      class="fixed inset-0 z-50 flex items-start justify-center bg-ink/25 px-3 pt-[9vh] backdrop-blur-[2px] sm:px-4 sm:pt-[12vh]"
      @click.self="closePalette"
    >
      <div class="w-full max-w-[560px] overflow-hidden rounded-2xl border border-line bg-surface shadow-[0_24px_60px_-18px_rgba(16,24,40,0.35)]">
        <div class="flex items-center gap-2.5 border-b border-line px-4 py-3">
          <Search :size="15" class="text-muted" />
          <input
            ref="inputRef"
            v-model="keyword"
            class="h-7 min-w-0 flex-1 bg-transparent text-[13px] outline-none placeholder:text-muted"
            placeholder="搜知识点，回车跳到图谱定位"
            @keydown="onPaletteKeydown"
          />
          <kbd class="hidden rounded-md bg-tint px-1.5 py-0.5 text-[10px] text-muted sm:inline">Esc</kbd>
        </div>
        <div v-if="paletteLoading && !concepts.length" class="px-4 py-8 text-center text-[11.5px] text-muted">
          正在加载课程知识点…
        </div>
        <ul v-else-if="hits.length" class="max-h-[320px] overflow-y-auto p-1.5">
          <li
            v-for="(hit, i) in hits"
            :key="hit.id"
            class="flex cursor-pointer items-center justify-between gap-3 rounded-xl px-3 py-2.5"
            :class="i === activeIndex ? 'bg-tint' : 'hover:bg-tint-soft'"
            @mouseenter="activeIndex = i"
            @click="goConcept(hit)"
          >
            <div class="min-w-0">
              <p class="truncate text-[12.5px] font-medium text-ink">{{ hit.name }}</p>
              <p class="mt-0.5 truncate text-[10.5px] text-muted">{{ hit.desc || hit.chapter }}</p>
            </div>
            <span class="hidden shrink-0 rounded-full bg-tint-soft px-2 py-0.5 text-[10px] text-muted sm:inline">
              {{ hit.chapter }}
            </span>
          </li>
        </ul>
        <div v-else class="px-4 py-8 text-center text-[11.5px] text-muted">
          没找到匹配的知识点，换个关键词试试
        </div>
        <div class="flex items-center justify-between border-t border-line px-4 py-2 text-[10px] text-muted">
          <span>↑↓ 选择 · Enter 定位</span>
          <span class="hidden sm:inline">{{ shortcutHint }} / Esc 关闭</span>
        </div>
      </div>
    </div>
  </div>
</template>
