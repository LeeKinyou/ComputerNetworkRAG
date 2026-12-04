<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { useTheme } from '@/composables/useTheme'
import type { GraphLink, GraphNode } from '@/mock/data'
import { masteryLabel, masteryMap, type Mastery } from '@/mock/workbench'

use([GraphChart, TooltipComponent, CanvasRenderer])

const props = defineProps<{
  nodes: GraphNode[]
  links: GraphLink[]
  categories: { name: string }[]
  selectedId?: string | null
  mastery?: Record<string, Mastery>
  forceDark?: boolean
}>()

const emit = defineEmits<{ (e: 'select', id: string): void }>()

const el = ref<HTMLDivElement | null>(null)
let chart: ECharts | null = null
let observer: ResizeObserver | null = null
let rafId = 0

const size = ref({ w: 0, h: 0 })

const { isDark } = useTheme()

const masteryPalette: Record<Mastery, string> = {
  mastered: '#5DB98A',
  weak: '#E09A4C',
  new: '#8894AC',
}

/** 深色底上同样的颜色会显得发白，换成更深一档的同类色。 */
const masteryPaletteDark: Record<Mastery, string> = {
  mastered: '#4E9A78',
  weak: '#BF7F3A',
  new: '#6F7C96',
}

/** ECharts 的 graph 会把节点坐标的包围盒等比缩放到画布 80% 的内缩区（实测 6.x）。
 *  横向按同样 80% 铺满，就能保证 1 个坐标单位 = 1 个像素，HTML 图层的章节标题才能和节点列严格对齐。 */
const HSPAN = 0.8
/** 节点区竖向只占 72%，剩下的留白正好放章节标题与图例，最高的一列也不会顶到标题。 */
const VSPAN = 0.72

/** 章节色仅用于图例与标题左侧的标记点，不再和掌握度混在同一个圆上。 */
const CHAPTER_TONES = ['#5B7BD5', '#4C9AA8', '#7C6BC4', '#C08A4E', '#5F9E78', '#B06A72']

const theme = computed(() =>
  isDark.value || props.forceDark
    ? {
        tooltipBg: 'rgba(19,21,25,0.96)',
        tooltipBorder: '#2a2d35',
        tooltipText: '#f2f3f5',
        tooltipDim: '#9aa1ad',
        label: '#d5d9e0',
        labelDim: 'rgba(213,217,224,0.55)',
        halo: '#14161b',
        nodeBorder: '#0f1115',
        nodeShadow: 'rgba(0,0,0,0.5)',
        accent: '#7BA2FF',
        edges: { prerequisite: '#6E9BFF', contains: '#4A505C', related: '#3D434E' },
      }
    : {
        tooltipBg: 'rgba(255,255,255,0.97)',
        tooltipBorder: '#e7e8ee',
        tooltipText: '#111318',
        tooltipDim: '#7b828f',
        label: '#333845',
        labelDim: 'rgba(51,56,69,0.55)',
        halo: '#ffffff',
        nodeBorder: '#ffffff',
        nodeShadow: 'rgba(16,24,40,0.12)',
        accent: '#2F6BFF',
        edges: { prerequisite: '#6C93E8', contains: '#AEB8C9', related: '#C2C9D6' },
      },
)

const masteryOf = (id: string): Mastery => (props.mastery ?? masteryMap)[id] ?? 'new'

const focus = computed(() => {
  if (!props.selectedId) return null
  const ids = new Set<string>([props.selectedId])
  for (const link of props.links) {
    if (link.source === props.selectedId) ids.add(link.target)
    if (link.target === props.selectedId) ids.add(link.source)
  }
  return ids
})

const laneCount = computed(() => Math.max(1, props.categories.length))

/** 章节列标题：位置按同一套跨度算，正好落在每列节点的正上方。 */
const laneHeaders = computed(() => {
  const n = laneCount.value
  return Array.from({ length: n }, (_, i) => {
    const left = (0.5 - HSPAN / 2 + (HSPAN * i) / (n - 1 || 1)) * 100
    const width = ((HSPAN / (n - 1 || 1)) * 100) || HSPAN * 100
    return {
      key: i,
      index: String(i + 1).padStart(2, '0'),
      title: props.categories[i]?.name ?? '',
      tone: CHAPTER_TONES[i % CHAPTER_TONES.length],
      style: { left: `${left}%`, width: `${width}%` },
    }
  })
})

interface Layout {
  positions: Record<string, [number, number]>
  gap: number
  /** 节点半径随间距收缩，保证小屏上也不会互相压住。 */
  sizeScale: number
  laneSpan: number
}

/** 章节列布局：每章一列，列内按度数从中间向两端交错排开，
 *  主干概念落在列的中线，跨列的关系线自然收束在画面中部，不会横穿整张图。 */
function computeLayout(): Layout {
  const n = laneCount.value
  const w = size.value.w || 900
  const h = size.value.h || 560
  const groups: GraphNode[][] = Array.from({ length: n }, () => [])
  for (const node of props.nodes) {
    const key = Math.min(n - 1, Math.max(0, Number(node.category) || 0))
    groups[key].push(node)
  }
  for (const group of groups) group.sort((a, b) => (b.value ?? 0) - (a.value ?? 0))

  const maxSpan = Math.max(2, ...groups.map((group) => 2 * Math.ceil((group.length - 1) / 2)))
  // 纵向排满节点区；奇数列再下移小半行，相邻列的标签就不会在同一高度撞在一起
  const stagger = 0.5
  const gap = Math.min(64, (h * VSPAN) / (maxSpan + stagger))

  const positions: Record<string, [number, number]> = {}
  const laneSpan = n === 1 ? 0 : (w * HSPAN) / (n - 1)
  groups.forEach((group, column) => {
    const x = n === 1 ? 0 : (-w * HSPAN) / 2 + column * laneSpan
    const dy = column % 2 === 1 ? gap * stagger : 0
    group.forEach((node, index) => {
      const slot = index % 2 === 0 ? index / 2 : -(index + 1) / 2
      positions[node.id] = [x, slot * gap + dy]
    })
  })

  return { positions, gap, sizeScale: Math.min(1, Math.max(0.62, gap / 46)), laneSpan }
}

function mixColor(hex: string, target: string, amount: number) {
  const parse = (value: string) => {
    const raw = value.replace('#', '')
    return [0, 2, 4].map((i) => parseInt(raw.slice(i, i + 2), 16))
  }
  const from = parse(hex)
  const to = parse(target)
  const channel = (i: number) => Math.round(from[i] + (to[i] - from[i]) * amount)
  return `rgb(${channel(0)},${channel(1)},${channel(2)})`
}

function tint(hex: string, amount: number) {
  return mixColor(hex, '#ffffff', amount)
}

function shade(hex: string, amount: number) {
  return mixColor(hex, '#0e1014', amount)
}

function escapeHtml(text: string) {
  return text.replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[ch] as string)
}

/** 按可用像素裁断标签：中文算一个字宽，西文算半个，超出就用省略号收尾。 */
function clipLabel(text: string, maxPx: number, fontSize: number) {
  let used = 0
  let out = ''
  for (const ch of text) {
    const width = /[\u3000-\u9fff\uff00-\uffef]/.test(ch) ? fontSize : fontSize * 0.56
    if (used + width > maxPx - fontSize * 0.5) break
    used += width
    out += ch
  }
  return out.length < text.length ? `${out}…` : text
}

function buildOption() {
  const t = theme.value
  const layout = computeLayout()
  const compact = (size.value.w || 900) < 620

  // 每章给度数最高的两三个概念挂常驻标签，其余靠悬停与右栏，避免五十多个名字糊成一团
  const labelled = new Set<string>()
  /** 每章的主概念：它的圆最大，标签要再收窄一点才不会压到隔壁列的主概念。 */
  const hubIds = new Set<string>()
  const perLane: Record<number, GraphNode[]> = {}
  for (const node of props.nodes) {
    const key = Math.min(laneCount.value - 1, Math.max(0, Number(node.category) || 0))
    ;(perLane[key] ??= []).push(node)
  }
  const maxLabels = compact ? 2 : 3
  for (const list of Object.values(perLane)) {
    const ranked = [...list].sort((a, b) => (b.value ?? 0) - (a.value ?? 0))
    if (ranked[0]) hubIds.add(ranked[0].id)
    for (const node of ranked.slice(0, maxLabels)) labelled.add(node.id)
  }
  if (props.selectedId) labelled.add(props.selectedId)

  const degreeOf = (node: GraphNode) => Math.max(2, node.value ?? 2)
  const dark = isDark.value || Boolean(props.forceDark)
  const palette = dark ? masteryPaletteDark : masteryPalette
  const columnOf = (node: GraphNode) => Math.min(laneCount.value - 1, Math.max(0, Number(node.category) || 0))
  const radiusOf = (node: GraphNode) =>
    (5 + Math.pow(degreeOf(node), 0.68) * 4.4 + (node.id === props.selectedId ? 2 : 0)) * layout.sizeScale
  /** 标签朝列缝里放：左半边向右、右半边向左，配合奇偶列错位，一列缝里两列文字也不会撞。 */
  const sideOf = (column: number) => (column * 2 < laneCount.value ? 1 : -1)
  const byColumn: Record<number, { y: number; radius: number }[]> = {}
  for (const node of props.nodes) {
    const position = layout.positions[node.id] ?? [0, 0]
    ;(byColumn[columnOf(node)] ??= []).push({ y: position[1], radius: radiusOf(node) })
  }
  const fontSize = compact ? 9.5 : 10.5
  /** 标签可用宽度：扣掉自己的半径、邻列同排节点的半径和一点呼吸位，避免文字爬到隔壁圆上。 */
  const labelRoom = (node: GraphNode) => {
    const [, y] = layout.positions[node.id] ?? [0, 0]
    const neighbours = (byColumn[columnOf(node) + sideOf(columnOf(node))] ?? []).filter(
      (item) => Math.abs(item.y - y) < layout.gap * 0.55,
    )
    const neighbourRadius = neighbours.length ? Math.max(...neighbours.map((item) => item.radius)) : 0
    return layout.laneSpan - radiusOf(node) - neighbourRadius - 18
  }

  return {
    backgroundColor: 'transparent',
    animationDuration: 320,
    animationEasing: 'cubicOut' as const,
    tooltip: {
      trigger: 'item',
      backgroundColor: t.tooltipBg,
      borderColor: t.tooltipBorder,
      borderWidth: 1,
      padding: [8, 11],
      textStyle: { color: t.tooltipText, fontSize: 11.5 },
      extraCssText: 'box-shadow: 0 10px 30px rgba(16,24,40,.16); border-radius: 10px;',
      formatter: (params: unknown) => {
        const p = params as { dataType?: string; data?: { name?: string; id?: string; value?: number } }
        if (p.dataType !== 'node' || !p.data) return ''
        const id = p.data.id ?? ''
        const node = props.nodes.find((item) => item.id === id)
        const chapter = node ? props.categories[Number(node.category)]?.name ?? '' : ''
        const state = masteryLabel[masteryOf(id)]
        return [
          `<div style="font-weight:600;font-size:12.5px;line-height:1.3">${escapeHtml(p.data.name ?? '')}</div>`,
          `<div style="margin-top:4px;color:${t.tooltipDim};font-size:10.5px">${escapeHtml(chapter)} · ${escapeHtml(state)} · ${p.data.value ?? 0} 条关系</div>`,
          `<div style="margin-top:2px;color:${t.tooltipDim};font-size:10px">点击查看详情</div>`,
        ].join('')
      },
    },
    series: [
      {
        type: 'graph',
        layout: 'none',
        roam: false,
        draggable: false,
        cursor: 'pointer',
        categories: props.categories,
        zoom: 1,
        data: props.nodes.map((node) => {
          const [x, y] = layout.positions[node.id] ?? [0, 0]
          const active = !focus.value || focus.value.has(node.id)
          const isSelected = node.id === props.selectedId
          const mastery = masteryOf(node.id)
          const base = palette[mastery]
          const degree = degreeOf(node)
          const radius = radiusOf(node)
          const column = columnOf(node)
          const labelRight = sideOf(column) > 0
          // 相邻两列的同类概念排在同一高度，标签再上下错开几个像素，文字就不会在列缝里叠住
          const labelShift = column % 2 === 1 ? 5 : -5
          const labelWidth = Math.min(layout.laneSpan * 0.95, Math.max(40, labelRoom(node)))
          return {
            id: node.id,
            name: node.name,
            value: node.value,
            category: node.category,
            x,
            y,
            symbolSize: radius * 2,
            itemStyle: {
              color: {
                type: 'radial',
                x: 0.4,
                y: 0.32,
                r: 0.8,
                colorStops: dark
                  ? [
                      { offset: 0, color: tint(base, 0.16) },
                      { offset: 1, color: shade(base, 0.34) },
                    ]
                  : [
                      { offset: 0, color: tint(base, mastery === 'new' ? 0.46 : 0.5) },
                      { offset: 1, color: tint(base, 0.0) },
                    ],
              },
              borderColor: isSelected ? t.accent : dark ? tint(base, 0.34) : tint(base, 0.1),
              borderWidth: isSelected ? 2.6 : degree >= 6 ? 2 : 1.5,
              shadowBlur: isSelected ? 16 : mastery === 'weak' ? 10 : 4,
              shadowColor: isSelected
                ? 'rgba(76,125,240,0.35)'
                : mastery === 'weak'
                  ? 'rgba(224,154,76,0.4)'
                  : t.nodeShadow,
              opacity: active ? 1 : 0.7,
            },
            label: {
              show: labelled.has(node.id),
              position: labelRight ? 'right' : 'left',
              distance: compact ? 6 : 8,
              offset: [0, labelShift],
              fontSize,
              fontWeight: isSelected ? 600 : hubIds.has(node.id) ? 560 : 420,
              color: active ? t.label : t.labelDim,
              // 白色描边把字从连线上"抠"出来，箭头和虚线再也不会横穿文字
              textBorderColor: t.halo,
              textBorderWidth: 3,
              formatter: () => clipLabel(node.name, labelWidth, fontSize),
            },
          }
        }),
        links: props.links.map((link) => {
          const kind = link.kind === 'prerequisite' ? 'prerequisite' : link.kind === 'contains' ? 'contains' : 'related'
          const adjacent = Boolean(
            props.selectedId && (link.source === props.selectedId || link.target === props.selectedId),
          )
          const dimmed = Boolean(focus.value && !adjacent)
          return {
            source: link.source,
            target: link.target,
            symbol: kind === 'prerequisite' ? ['none', 'arrow'] : ['none', 'none'],
            symbolSize: kind === 'prerequisite' ? 5.5 : 0,
            lineStyle: {
              color: kind === 'prerequisite' && adjacent ? t.accent : t.edges[kind],
              width: adjacent ? 2.1 : kind === 'prerequisite' ? 1.55 : 1,
              type: kind === 'contains' ? [4, 4] : 'solid',
              curveness: kind === 'related' ? 0.09 : 0.05,
              opacity: dimmed ? 0.06 : adjacent ? 0.95 : kind === 'related' ? 0.55 : kind === 'contains' ? 0.7 : 0.85,
            },
          }
        }),
        lineStyle: { curveness: 0.06 },
        layoutAnimation: false,
        emphasis: {
          focus: 'adjacency',
          scale: 1.08,
          itemStyle: {
            borderColor: t.accent,
            borderWidth: 2.4,
            shadowBlur: 18,
            shadowColor: 'rgba(47,107,255,0.34)',
          },
          lineStyle: { width: 2, opacity: 1, color: t.edges.prerequisite },
          label: { show: true, fontWeight: 600, color: t.label, textBorderColor: t.halo, textBorderWidth: 3 },
        },
        // 悬停只做"轻压暗"，压太狠会让整张图在演示时塌掉
        blur: {
          itemStyle: { opacity: 0.55 },
          lineStyle: { opacity: 0.22 },
          label: { opacity: 0.32 },
        },
        edgeLabel: { show: false },
      },
    ],
  }
}

function redraw() {
  if (!chart) return
  chart.setOption(buildOption(), true)
}

onMounted(() => {
  if (!el.value) return
  size.value = { w: el.value.clientWidth, h: el.value.clientHeight }
  chart = init(el.value)
  chart.setOption(buildOption())
  chart.on('click', (params) => {
    const p = params as unknown as { dataType?: string; data?: { id?: string } }
    if (p.dataType === 'node' && p.data?.id) emit('select', p.data.id)
  })
  observer = new ResizeObserver(() => {
    if (rafId) return
    rafId = requestAnimationFrame(() => {
      rafId = 0
      if (!el.value || !chart) return
      const w = el.value.clientWidth
      const h = el.value.clientHeight
      if (!w || !h) return
      if (Math.abs(w - size.value.w) < 1 && Math.abs(h - size.value.h) < 1) {
        chart.resize()
        return
      }
      size.value = { w, h }
      chart.resize()
      // 位置是按画布尺寸算的，尺寸一变必须整图重排，否则标题会和列错位
      redraw()
    })
  })
  observer.observe(el.value)
})

watch(
  () => props.selectedId,
  () => redraw(),
)

// 图谱是异步加载的：节点/关系/掌握度回填后必须重绘，否则画布一直停留在内置示意数据
watch(
  () => [props.nodes, props.links, props.mastery] as const,
  () => redraw(),
)

watch([isDark, () => props.forceDark], () => redraw())

onBeforeUnmount(() => {
  if (rafId) cancelAnimationFrame(rafId)
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div
    class="relative h-full w-full"
    :data-canvas="`${Math.round(size.w)}x${Math.round(size.h)}`"
  >
    <!-- 章节标题：铺在画布上方的留白带里，和每一列节点严格对齐 -->
    <div class="pointer-events-none absolute inset-x-0 top-0 z-10 flex h-[10%] items-end">
      <div
        v-for="lane in laneHeaders"
        :key="lane.key"
        class="absolute flex -translate-x-1/2 items-baseline gap-1.5 pb-1.5"
        :style="lane.style"
      >
        <span class="shrink-0 text-[8.5px] font-medium tabular-nums leading-none text-muted/75">
          {{ lane.index }}
        </span>
        <span class="flex min-w-0 items-center gap-1.5">
          <span class="h-1.5 w-1.5 shrink-0 rounded-full" :style="{ backgroundColor: lane.tone }" />
          <span class="truncate text-[11px] font-medium leading-none tracking-tight text-subink">
            {{ lane.title }}
          </span>
        </span>
      </div>
    </div>
    <div ref="el" class="h-full w-full" />
  </div>
</template>

