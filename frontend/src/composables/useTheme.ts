import { ref, watch } from 'vue'

const isDark = ref(false)
let initialized = false

function applyTheme() {
  if (typeof document === 'undefined') return
  document.documentElement.classList.toggle('dark', isDark.value)
  document.documentElement.style.colorScheme = isDark.value ? 'dark' : 'light'
  try {
    localStorage.setItem('cnrag-theme', isDark.value ? 'dark' : 'light')
  } catch {
    // 隐私模式可能禁用 localStorage
  }
}

/** 在挂载应用前初始化主题并注册单一模块级监听，避免深色用户访问 /login 时闪白。 */
export function initTheme() {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  let saved: string | null = null
  try {
    saved = localStorage.getItem('cnrag-theme')
  } catch {
    saved = null
  }
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches
  isDark.value = saved ? saved === 'dark' : prefersDark
  applyTheme()
  watch(isDark, applyTheme)
}

export function useTheme() {
  initTheme()

  function toggle() {
    isDark.value = !isDark.value
  }

  return { isDark, toggle }
}
