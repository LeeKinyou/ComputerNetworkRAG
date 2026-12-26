/** 登录态：cookie 由后端下发，前端只缓存 /auth/me 的结果。 */

import { computed, ref } from 'vue'
import { ApiError, api } from '@/api/client'
import {
  clearStudentState,
  loadStudents,
  lockStudent,
  resetStudent,
  unlockStudent,
} from '@/composables/useStudent'

export interface AuthUser {
  username: string
  role: 'teacher' | 'student'
  user_key: string
  display_name: string
  note?: string
}

export interface DemoAccount {
  username: string
  password: string
  role: 'teacher' | 'student'
  label: string
  hint: string
}

interface MeResponse {
  authenticated: boolean
  auth_enabled: boolean
  beta_mode?: boolean
  demo_accounts?: DemoAccount[]
  user: AuthUser | null
}

interface LoginResponse {
  authenticated: boolean
  user: AuthUser
}

const user = ref<AuthUser | null>(null)
const authEnabled = ref(true)
const betaMode = ref(false)
const demoAccounts = ref<DemoAccount[]>([])
const authError = ref('')
const ready = ref(false)

/** 统一教师权限判定：登录教师或本地免鉴权演示态均具备教师权限。 */
const isTeacher = computed(() => user.value?.role === 'teacher' || !authEnabled.value)
/** 严格登录为教师账号（区分本地免鉴权演示态）。 */
const isTeacherAccount = computed(() => user.value?.role === 'teacher')

/** 学生登录后把「当前学生」钉在自己身上；教师或免鉴权演示模式开放学生名单。 */
async function bindIdentity(account: AuthUser | null, resetTeacherView = false) {
  if (!account) {
    if (!authEnabled.value) {
      unlockStudent()
      await loadStudents()
    }
    return
  }
  await loadStudents()
  if (account.role === 'student') {
    lockStudent(account.user_key, account.display_name)
    return
  }
  unlockStudent()
  if (resetTeacherView) resetStudent()
}

async function refresh(): Promise<boolean> {
  authError.value = ''
  try {
    const me = await api.get<MeResponse>('/auth/me')
    authEnabled.value = me.auth_enabled
    betaMode.value = Boolean(me.beta_mode)
    demoAccounts.value = Array.isArray(me.demo_accounts) ? me.demo_accounts : []
    user.value = me.user
    ready.value = true
    await bindIdentity(me.user)
    return me.authenticated
  } catch (exc) {
    if (exc instanceof ApiError && exc.status === 401) {
      user.value = null
      ready.value = true
      return false
    }
    // 后端瞬断/5xx 时不把 ready 永久锁死，允许下一次路由切换自动重试
    authError.value = '暂时无法连接认证服务，请确认服务正常后刷新页面。'
    user.value = null
    return false
  }
}

async function login(username: string, password: string): Promise<AuthUser> {
  authError.value = ''
  const result = await api.post<LoginResponse>('/auth/login', { username, password })
  user.value = result.user
  ready.value = true
  await bindIdentity(result.user, true)
  return result.user
}

function clearAuth() {
  user.value = null
  clearStudentState()
}

async function logout(): Promise<void> {
  try {
    await api.post('/auth/logout')
  } finally {
    clearAuth()
  }
}

export function useAuth() {
  return {
    user,
    authEnabled,
    betaMode,
    demoAccounts,
    authError,
    isTeacher,
    isTeacherAccount,
    ready,
    refresh,
    login,
    logout,
    clearAuth,
  }
}
