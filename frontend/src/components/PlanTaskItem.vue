<script setup lang="ts">
import { BookOpen, ClipboardList, CircleHelp, Clock, EyeOff, PenLine } from 'lucide-vue-next'
import { useRouter } from 'vue-router'
import type { LearningTask } from '@/api/client'

defineProps<{ task: LearningTask; index?: number; skippable?: boolean }>()
const emit = defineEmits<{ (e: 'skip', conceptId: string): void }>()

const router = useRouter()

const actionMeta: Record<string, { label: string; cls: string }> = {
  review: { label: '复习', cls: 'bg-warn/10 text-warn' },
  learn: { label: '入门', cls: 'bg-brand-soft text-brand' },
  practice: { label: '巩固', cls: 'bg-success/10 text-success' },
  submit: { label: '作业', cls: 'bg-brand-soft text-brand' },
}

function goLearn(conceptId?: string | null) {
  if (conceptId) void router.push({ path: `/learn/${conceptId}` })
}

function goPractice(conceptId?: string | null) {
  void router.push({ path: '/practice', query: { concept: conceptId ?? '' } })
}

function goAsk(title: string) {
  void router.push({ path: '/chat', query: { q: `帮我讲清楚「${title}」这个知识点` } })
}

function goAssignment(id?: string | null) {
  void router.push(id ? { path: '/assignments', query: { focus: id } } : { path: '/assignments' })
}
</script>

<template>
  <div class="flex flex-wrap items-start gap-x-3 gap-y-2 rounded-xl border border-line bg-tint-soft px-3.5 py-3 sm:px-4">
    <span
      v-if="index !== undefined"
      class="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-surface text-[11px] font-semibold text-muted"
    >
      {{ index + 1 }}
    </span>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span class="text-[13px] font-medium text-ink">{{ task.title }}</span>
        <span class="rounded-full px-1.5 py-0.5 text-[10.5px] font-medium" :class="actionMeta[task.action]?.cls">
          {{ actionMeta[task.action]?.label }}
        </span>
        <span class="text-[11px] text-muted">{{ task.chapter_title }}</span>
        <span class="inline-flex items-center gap-1 text-[10.5px] text-muted sm:hidden">
          <Clock :size="10.5" />
          {{ task.minutes }} 分钟
        </span>
      </div>
      <p class="mt-1 text-[11.5px] leading-relaxed text-muted">{{ task.reason }}</p>
    </div>
    <span class="mt-0.5 hidden shrink-0 items-center gap-1 text-[11px] text-muted sm:flex">
      <Clock :size="11" />
      {{ task.minutes }} 分钟
    </span>
    <div class="mt-1 flex w-full shrink-0 flex-wrap items-center justify-end gap-1.5 sm:mt-0.5 sm:w-auto">
      <button
        v-if="task.kind === 'assignment'"
        class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-brand/40 hover:text-brand"
        @click="goAssignment(task.assignment_id)"
      >
        <ClipboardList :size="12" />
        去作业
      </button>
      <template v-else>
        <button
          v-if="task.concept_id && (task.action === 'learn' || task.action === 'review')"
          class="pill-btn h-8 px-3 text-[11px]"
          :class="
            task.action === 'learn'
              ? 'bg-ink text-canvas hover:opacity-90'
              : 'border border-line bg-surface text-subink hover:border-brand/40 hover:text-brand'
          "
          @click="goLearn(task.concept_id)"
        >
          <BookOpen :size="12" />
          {{ task.action === 'learn' ? '先学习' : '看导学' }}
        </button>
        <button
          class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-brand/40 hover:text-brand"
          @click="goPractice(task.concept_id)"
        >
          <PenLine :size="12" />
          去练习
        </button>
        <button
          class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-line-strong hover:text-ink"
          @click="goAsk(task.title)"
        >
          <CircleHelp :size="12" />
          去问
        </button>
        <button
          v-if="skippable && task.concept_id"
          class="pill-btn h-8 border border-line bg-surface px-2.5 text-[11px] text-muted hover:border-line-strong hover:text-subink"
          title="暂缓这个概念，之后可在上方恢复"
          @click="emit('skip', task.concept_id)"
        >
          <EyeOff :size="12" />
          暂缓
        </button>
      </template>
    </div>
  </div>
</template>
