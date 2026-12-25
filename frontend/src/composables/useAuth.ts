/** 登录态：cookie 由后端下发，前端只缓存 /auth/me 的结果。 */

import { computed, ref } from 'vue'
import { api } from '@/api/client'
import { loadStudents, lockStudent, resetStudent, unlockStudent } from '@/composables/useStudent'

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
  try {
    const me = await api.get<MeResponse>('/auth/me')
    authEnabled.value = me.auth_enabled
    betaMode.value = Boolean(me.beta_mode)
    demoAccounts.value = Array.isArray(me.demo_accounts) ? me.demo_accounts : []
    user.value = me.user
    await bindIdentity(me.user)
    return me.authenticated
  } catch {
    user.value = null
    return false
  } finally {
    ready.value = true
  }
}

async function login(username: string, password: string): Promise<AuthUser> {
  const result = await api.post<LoginResponse>('/auth/login', { username, password })
  user.value = result.user
  await bindIdentity(result.user, true)
  return result.user
}

async function logout(): Promise<void> {
  try {
    await api.post('/auth/logout')
  } finally {
    user.value = null
    unlockStudent()
  }
}

export function useAuth() {
  return { user, authEnabled, betaMode, demoAccounts, isTeacher, isTeacherAccount, ready, refresh, login, logout }
}
