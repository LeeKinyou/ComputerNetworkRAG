<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  ClipboardList,
  FileText,
  PenLine,
  RefreshCw,
  Sparkles,
  Waypoints,
} from 'lucide-vue-next'
import { api } from '@/api/client'
import type { AnalyticsConcept, GraphDto, PracticeQuestion } from '@/api/client'
import { useStudent } from '@/composables/useStudent'

interface ConceptSource {
  document_id?: string
  chunk_id?: string
  title: string
  locator?: { section_path?: string[]; page?: number | null }
  excerpt?: string
}

interface ConceptDetailDto {
  id: string
  title: string
  description: string
  chapter_id: string | null
  node_kind?: string
  question_count?: number
  edges: { source: string; target: string; kind: string }[]
  sources: ConceptSource[]
}

const route = useRoute()
const { currentKey } = useStudent()

const conceptId = computed(() => String(route.params.id ?? ''))
const loading = ref(true)
const loadError = ref('')
const detail = ref<ConceptDetailDto | null>(null)
const graph = ref<GraphDto | null>(null)
const metrics = ref<Record<string, AnalyticsConcept>>({})
const sampleQuestions = ref<PracticeQuestion[]>([])

const stateMeta: Record<string, { label: string; cls: string }> = {
  mastered: { label: '已掌握', cls: 'bg-success/12 text-success' },
  normal: { label: '一般', cls: 'bg-brand-soft text-brand' },
  weak: { label: '薄弱', cls: 'bg-warn/12 text-warn' },
  no_data: { label: '未练', cls: 'bg-tint text-muted' },
}

const difficultyLabel: Record<string, string> = { easy: '基础', medium: '进阶', hard: '挑战' }

const nodeMap = computed(() => {
  const map: Record<string, { id: string; name: string; chapter_id: string | null }> = {}
  for (const node of graph.value?.nodes ?? []) {
    map[node.id] = { id: node.id, name: node.name, chapter_id: node.chapter_id }
  }
  return map
})

const chapterTitle = computed(() => {
  if (!detail.value?.chapter_id || !graph.value) return ''
  return graph.value.chapters.find((c) => c.id === detail.value?.chapter_id)?.title ?? ''
})

const myMetric = computed(() => (conceptId.value ? metrics.value[conceptId.value] ?? null : null))

const prerequisites = computed(() => {
  if (!detail.value) return []
  return detail.value.edges
    .filter((edge) => edge.kind === 'prerequisite' && edge.target === detail.value!.id)
    .map((edge) => ({
      id: edge.source,
      name: nodeMap.value[edge.source]?.name ?? edge.source,
      state: metrics.value[edge.source]?.state ?? 'no_data',
    }))
})

const nextConcepts = computed(() => {
  if (!detail.value) return []
  return detail.value.edges
    .filter((edge) => edge.kind === 'prerequisite' && edge.source === detail.value!.id)
    .map((edge) => ({
      id: edge.target,
      name: nodeMap.value[edge.target]?.name ?? edge.target,
      state: metrics.value[edge.target]?.state ?? 'no_data',
    }))
})

const relatedConcepts = computed(() => {
  if (!detail.value) return []
  const excluded = new Set([
    detail.value.id,
    ...prerequisites.value.map((p) => p.id),
    ...nextConcepts.value.map((n) => n.id),
  ])
  const ids = new Set<string>()
  for (const edge of detail.value.edges) {
    const other = edge.source === detail.value.id ? edge.target : edge.source
    if (!excluded.has(other)) ids.add(other)
  }
  return [...ids].slice(0, 6).map((id) => ({
    id,
    name: nodeMap.value[id]?.name ?? id,
    state: metrics.value[id]?.state ?? 'no_data',
  }))
})

function sourceLocator(source: ConceptSource): string {
  const parts = [...(source.locator?.section_path ?? [])]
  if (source.locator?.page) parts.push(`第 ${source.locator.page} 页`)
  return parts.join(' / ') || '正文片段'
}

const askPrompt = computed(() =>
  detail.value
    ? `请先用通俗例子讲清楚「${detail.value.title}」的核心原理，再指出考试和做题最容易踩的坑。`
    : '',
)

async function load() {
  if (!conceptId.value) return
  loading.value = true
  loadError.value = ''
  const uq = currentKey.value ? `?user_key=${currentKey.value}` : ''
  const [detailRes, graphRes, metricsRes, qRes] = await Promise.allSettled([
    api.get<ConceptDetailDto>(`/concepts/${conceptId.value}`),
    graph.value ? Promise.resolve(graph.value) : api.get<GraphDto>('/courses/course_cn/graph'),
    api.get<{ items: AnalyticsConcept[] }>(`/analytics/concepts${uq}`),
    api.get<{ items: PracticeQuestion[] }>(`/questions?concept_id=${conceptId.value}&limit=3&shuffle=false`),
  ])

  if (detailRes.status === 'fulfilled') {
    detail.value = detailRes.value
  } else {
    detail.value = null
    loadError.value = '知识点内容加载失败，请确认链接有效后重试。'
  }
  if (graphRes.status === 'fulfilled') graph.value = graphRes.value
  if (metricsRes.status === 'fulfilled') {
    const map: Record<string, AnalyticsConcept> = {}
    for (const item of metricsRes.value.items ?? []) map[item.concept_id] = item
    metrics.value = map
  }
  sampleQuestions.value = qRes.status === 'fulfilled' ? qRes.value.items ?? [] : []
  loading.value = false
}

onMounted(load)
watch([conceptId, currentKey], load)
</script>

<template>
  <div class="animate-fade-up page">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-2">
        <RouterLink
          to="/path"
          class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-line-strong hover:text-ink"
        >
          <ArrowLeft :size="12" />
          返回学习计划
        </RouterLink>
        <span v-if="chapterTitle" class="rounded-full bg-tint px-2.5 py-1 text-[10.5px] text-muted">
          {{ chapterTitle }}
        </span>
      </div>
      <RouterLink
        v-if="detail"
        :to="{ path: '/graph', query: { focus: detail.id } }"
        class="pill-btn h-8 border border-line bg-surface px-3 text-[11px] text-subink hover:border-line-strong hover:text-ink"
      >
        <Waypoints :size="12" />
        在图谱中定位
      </RouterLink>
    </div>

    <div
      v-if="loadError"
      class="mt-5 flex items-center justify-between gap-3 rounded-2xl border border-warn/35 bg-warn/8 px-4 py-3 text-[11.5px] text-warn"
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

    <div v-else-if="loading && !detail" class="surface mt-5 p-10 text-center text-[12px] text-muted">
      正在整理概念讲解与原文出处…
    </div>

    <div v-else-if="detail" class="mt-5 grid grid-cols-[minmax(0,1fr)] items-start gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
      <div class="flex flex-col gap-4">
        <section class="surface p-5 sm:p-6">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p class="flex items-center gap-1.5 text-[11px] text-brand">
                <BookOpen :size="12" />
                概念导学
              </p>
              <h1 class="mt-1 text-[22px] font-semibold leading-tight tracking-[-0.025em] sm:text-[26px]">
                {{ detail.title }}
              </h1>
            </div>
            <span
              class="rounded-full px-2.5 py-1 text-[11px] font-medium"
              :class="stateMeta[myMetric?.state ?? 'no_data']?.cls"
            >
              {{ stateMeta[myMetric?.state ?? 'no_data']?.label }}
              <template v-if="myMetric?.attempts"> · {{ myMetric.rate }}%（{{ myMetric.attempts }} 题）</template>
            </span>
          </div>

          <p class="mt-4 text-[13.5px] leading-[1.85] text-subink">
            {{ detail.description || '暂无该概念的简介描述，可以先阅读下方课程原文或向助教提问。' }}
          </p>

          <div class="mt-5 flex flex-wrap items-center gap-2 border-t border-line pt-4">
            <RouterLink
              :to="{ path: '/practice', query: { concept: detail.id } }"
              class="pill-btn h-9 bg-ink px-4 text-[12px] text-canvas hover:opacity-90"
            >
              <PenLine :size="13" />
              学完了，去做练习
              <span v-if="detail.question_count" class="opacity-75">（{{ detail.question_count }} 题）</span>
            </RouterLink>
            <RouterLink
              :to="{ path: '/chat', query: { q: askPrompt } }"
              class="pill-btn h-9 border border-line bg-surface px-4 text-[12px] text-subink hover:border-brand/40 hover:text-brand"
            >
              <Sparkles :size="13" />
              让助教举个例子
            </RouterLink>
          </div>
        </section>

        <section class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-5 py-3.5">
            <div class="flex items-center gap-2">
              <FileText :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">课程原文精读</h2>
            </div>
            <span class="text-[10.5px] text-muted">{{ detail.sources.length }} 段出处</span>
          </header>
          <div v-if="detail.sources.length" class="divide-y divide-line">
            <article v-for="(source, idx) in detail.sources" :key="`${source.chunk_id ?? idx}`" class="p-5">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <p class="text-[12px] font-medium text-ink">
                  {{ source.title }}
                  <span class="ml-1.5 font-normal text-muted">· {{ sourceLocator(source) }}</span>
                </p>
                <RouterLink
                  v-if="source.document_id"
                  :to="{
                    path: '/documents',
                    query: { doc: source.document_id, ...(source.chunk_id ? { chunk: source.chunk_id } : {}) },
                  }"
                  class="flex items-center gap-1 text-[10.5px] text-brand hover:underline"
                >
                  去知识库看上下文
                  <ArrowRight :size="11" />
                </RouterLink>
              </div>
              <p v-if="source.excerpt" class="mt-2 whitespace-pre-wrap text-[12.5px] leading-[1.8] text-subink">
                {{ source.excerpt }}
              </p>
            </article>
          </div>
          <div v-else class="px-5 py-8 text-center text-[11.5px] text-muted">
            课程文档里暂未直接检索到对应原文片段，可以点上方「让助教举个例子」快速理解。
          </div>
        </section>

        <section v-if="sampleQuestions.length" class="surface overflow-hidden">
          <header class="flex items-center justify-between border-b border-line px-5 py-3.5">
            <div class="flex items-center gap-2">
              <ClipboardList :size="14" class="text-muted" />
              <h2 class="text-[12.5px] font-medium">配套检验题预览</h2>
            </div>
            <RouterLink
              :to="{ path: '/practice', query: { concept: detail.id } }"
              class="flex items-center gap-1 text-[10.5px] text-brand hover:underline"
            >
              全部开练
              <ArrowRight :size="11" />
            </RouterLink>
          </header>
          <ul class="divide-y divide-line">
            <li v-for="q in sampleQuestions" :key="q.id" class="px-5 py-3">
              <RouterLink
                :to="{ path: '/practice', query: { concept: detail.id } }"
                class="flex items-center justify-between gap-3 text-[12px] text-subink hover:text-ink"
              >
                <span class="min-w-0 flex-1 truncate">{{ q.stem }}</span>
                <span class="shrink-0 rounded bg-tint px-1.5 py-0.5 text-[10px] text-muted">
                  {{ difficultyLabel[q.difficulty] ?? '进阶' }}
                </span>
              </RouterLink>
            </li>
          </ul>
        </section>
      </div>

      <div class="flex flex-col gap-4">
        <section class="surface p-4">
          <h2 class="text-[12px] font-medium text-ink">先修检查</h2>
          <p class="mt-1 text-[10.5px] text-muted">学本概念前建议先确认已理解这些前置知识。</p>
          <ul v-if="prerequisites.length" class="mt-3 space-y-2">
            <li v-for="pre in prerequisites" :key="pre.id">
              <RouterLink
                :to="`/learn/${pre.id}`"
                class="flex items-center justify-between rounded-xl border border-line bg-tint-soft px-3 py-2 text-[11.5px] text-subink transition-colors hover:border-brand/35 hover:text-ink"
              >
                <span>{{ pre.name }}</span>
                <span class="rounded-full px-1.5 py-0.5 text-[9.5px]" :class="stateMeta[pre.state]?.cls">
                  {{ stateMeta[pre.state]?.label }}
                </span>
              </RouterLink>
            </li>
          </ul>
          <p v-else class="mt-3 text-[11px] text-muted">无硬性前置依赖，可直接开始学习。</p>
        </section>

        <section v-if="nextConcepts.length || relatedConcepts.length" class="surface p-4">
          <template v-if="nextConcepts.length">
            <h2 class="text-[12px] font-medium text-ink">学完后继续</h2>
            <div class="mt-2.5 flex flex-wrap gap-1.5">
              <RouterLink
                v-for="item in nextConcepts"
                :key="item.id"
                :to="`/learn/${item.id}`"
                class="flex items-center gap-1 rounded-full border border-brand/25 bg-brand-soft/60 px-2.5 py-1 text-[11px] text-brand hover:border-brand/50"
              >
                {{ item.name }}
                <ArrowRight :size="10" />
              </RouterLink>
            </div>
          </template>

          <template v-if="relatedConcepts.length">
            <h2 class="text-[12px] font-medium text-ink" :class="nextConcepts.length ? 'mt-4' : ''">相关概念</h2>
            <div class="mt-2.5 flex flex-wrap gap-1.5">
              <RouterLink
                v-for="item in relatedConcepts"
                :key="item.id"
                :to="`/learn/${item.id}`"
                class="rounded-full border border-line bg-tint-soft px-2.5 py-1 text-[11px] text-subink hover:border-line-strong hover:text-ink"
              >
                {{ item.name }}
              </RouterLink>
            </div>
          </template>
        </section>
      </div>
    </div>
  </div>
</template>
