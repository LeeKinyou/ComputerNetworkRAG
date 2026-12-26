import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './style.css'
import { setUnauthorizedHandler } from './api/client'
import { useAuth } from './composables/useAuth'
import { initTheme } from './composables/useTheme'

// 先初始化深浅色主题，确保 /login 等独立页也不闪白
initTheme()

const { clearAuth } = useAuth()

// 会话过期或被顶掉：清掉全部本地身份与学生缓存，带过期提示回登录页
setUnauthorizedHandler(() => {
  clearAuth()
  const current = router.currentRoute.value
  if (current.name !== 'login') {
    void router.replace({ path: '/login', query: { redirect: current.fullPath, expired: '1' } })
  }
})

createApp(App).use(createPinia()).use(router).mount('#app')
