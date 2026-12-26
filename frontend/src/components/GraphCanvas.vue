<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { init, use, type ECharts } from 'echarts/core'
import { GraphChart } from 'echarts/charts'
import { TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import { Minus, Plus, RotateCcw } from 'lucide-vue-next'
import { useTheme } from '@/composables/useTheme'
import { masteryLabel, type GraphLink, type GraphNode, type Mastery } from '@/types/course'

use([GraphChart, TooltipComponent, CanvasRenderer])

type GraphNodeView = Omit<GraphNode, 'refs'> & {
  refs?: unknown[]
  node_kind?: string
  question_count?: number
}

const props = defineProps<{
  nodes: GraphNodeView[]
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

/** 画布四周留白比例：外面这一圈留给标签和缩放操作。 */
const MARGIN = 0.09

/** 章节/分组色做节点填充：扩展到 10 组区分色，超过 6 章或含文档分组时不撞色。 */
const CHAPTER_TONES = [
  '#5B7BD5',
  '#4C9AA8',
  '#7C6BC4',
  '#C08A4E',
  '#5F9E78',
  '#B06A72',
  '#4F83B8',
  '#9A72B8',
  '#7B9A58',
  '#C2765A',
]

/** 掌握度只做描边，不再和章节抢填充色；未学也补浅灰描边与图例一致。 */
const MASTERY_RING: Record<Mastery, string> = {
  mastered: '#1E7A55',
  normal: '#3B71E8',
  weak: '#E2622B',
  new: '#B9C3D4',
}

const NODE_SYMBOL: Record<string, string> = {
  module: 'roundRect',
  topic: 'diamond',
  concept: 'circle',
}

const NODE_KIND_LABEL: Record<string, string> = {
  module: '模块',
  topic: '主题',
  concept: '知识点',
}

const theme = computed(() =>
  isDark.value || props.forceDark
    ? {
        tooltipBg: 'rgba(19,21,25,0.96)',
        tooltipBorder: '#2a2d35',
        tooltipText: '#f2f3f5',
        tooltipDim: '#9aa1ad',
        label: '#d5d9e0',
        halo: '#14161b',
        accent: '#7BA2FF',
        edges: { prerequisite: '#5C7FC8', contains: '#4A505C', related: '#3D434E' },
      }
    : {
        tooltipBg: 'rgba(255,255,255,0.97)',
        tooltipBorder: '#e7e8ee',
        tooltipText: '#111318',
        tooltipDim: '#7b828f',
        label: '#333845',
        halo: '#ffffff',
        accent: '#2F6BFF',
        edges: { prerequisite: '#8BA6E4', contains: '#B4BDCC', related: '#C4CBD8' },
      },
)

const masteryOf = (id: string): Mastery => (props.mastery ?? {})[id] ?? 'new'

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

const tint = (hex: string, amount: number) => mixColor(hex, '#ffffff', amount)
const shade = (hex: string, amount: number) => mixColor(hex, '#0d1016', amount)

function escapeHtml(text: string) {
  return text.replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[ch] as string)
}

function measure(text: string, fontSize: number) {
  let width = 0
  for (const ch of text) width += /[\u3000-\u9fff\uff00-\uffef]/.test(ch) ? fontSize : fontSize * 0.56
  return width
}

/** 按可用像素裁断标签：中文算一个字宽，西文算半个，超出就用省略号收尾。 */
function clipLabel(text: string, maxPx: number, fontSize: number) {
  if (measure(text, fontSize) <= maxPx) return text
  let used = 0
  let out = ''
  for (const ch of text) {
    const width = measure(ch, fontSize)
    if (used + width > maxPx - fontSize * 0.6) break
    used += width
    out += ch
  }
  return `${out}…`
}

type LabelPos = 'right' | 'left' | 'top' | 'bottom'

interface LabelPlacement {
  show: boolean
  pos: LabelPos
}

interface Layout {
  positions: Record<string, [number, number]>
  radius: Record<string, number>
  labels: Record<string, LabelPlacement>
}

interface GeometryCache {
  key: string
  w: number
  h: number
  positions: Record<string, [number, number]>
  radius: Record<string, number>
}

let geometryCache: GeometryCache | null = null
const currentZoom = ref(1)

function geometryKey(w: number, h: number): string {
  const nKey = props.nodes.map((n) => `${n.id}:${n.category}:${n.value ?? 2}`).join('|')
  const lKey = props.links.map((l) => `${l.source}>${l.target}:${l.kind ?? ''}`).join('|')
  return `${Math.round(w)}x${Math.round(h)}::${laneCount.value}::${nKey}::${lKey}`
}

/** 力导向网状布局（带几何缓存）：仅在节点/关系/画布尺寸变化时计算 360 轮坐标，点选节点或更新掌握度不再抖动。 */
function computeGeometry(): GeometryCache {
  const nodes = props.nodes
  const w = Math.max(320, size.value.w || 900)
  const h = Math.max(260, size.value.h || 600)
  const key = geometryKey(w, h)
  if (geometryCache && geometryCache.key === key) {
    return geometryCache
  }
  if (!nodes.length) {
    geometryCache = { key, w, h, positions: {}, radius: {} }
    return geometryCache
  }

  const n = nodes.length
  const chapters = laneCount.value
  const columnOf = (node: GraphNodeView) => Math.min(chapters - 1, Math.max(0, Number(node.category) || 0))
  const degreeOf = (node: GraphNodeView) => Math.max(2, node.value ?? 2)
  const sizeScale = Math.min(1.06, Math.max(0.7, Math.min(w, h) / 620))

  const radius: Record<string, number> = {}
  const index = new Map<string, number>()
  nodes.forEach((node, i) => {
    radius[node.id] = (7.4 + Math.pow(degreeOf(node), 0.62) * 3.1) * sizeScale
    index.set(node.id, i)
  })

  const boxW = w * (1 - 2 * MARGIN)
  const boxH = h * (1 - 2 * MARGIN)
  const ideal = Math.sqrt((boxW * boxH) / n) * 0.66

  const cols = Math.min(3, chapters)
  const rows = Math.ceil(chapters / cols)
  const centers = Array.from({ length: chapters }, (_, c) => {
    const col = c % cols
    const row = Math.floor(c / cols)
    const jitter = (((c * 37) % 7) / 7 - 0.5) * 1.2
    return {
      x: w / 2 + (col - (cols - 1) / 2) * boxW * 0.19 + jitter * 12,
      y: h / 2 + (row - (rows - 1) / 2) * boxH * 0.34 + jitter * 10,
    }
  })

  const xs = new Float64Array(n)
  const ys = new Float64Array(n)
  const lanes: number[][] = Array.from({ length: chapters }, () => [])
  nodes.forEach((node, i) => lanes[columnOf(node)].push(i))
  lanes.forEach((list, c) => {
    list.forEach((i, j) => {
      const angle = j * 2.3999632
      const spread = radius[nodes[i].id] + Math.sqrt(j) * ideal * 0.4
      xs[i] = centers[c].x + Math.cos(angle) * spread
      ys[i] = centers[c].y + Math.sin(angle) * spread
    })
  })

  const edges: { s: number; t: number; kind: GraphLink['kind'] }[] = []
  for (const link of props.links) {
    const s = index.get(link.source)
    const t = index.get(link.target)
    if (s === undefined || t === undefined) continue
    edges.push({ s, t, kind: link.kind ?? 'related' })
  }

  const dispX = new Float64Array(n)
  const dispY = new Float64Array(n)
  const iterations = 360
  for (let it = 0; it < iterations; it++) {
    dispX.fill(0)
    dispY.fill(0)
    const temperature = Math.min(boxW, boxH) * 0.09 * (1 - it / iterations) + 0.6

    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = xs[i] - xs[j]
        let dy = ys[i] - ys[j]
        let d2 = dx * dx + dy * dy
        if (d2 < 0.25) {
          dx = 0.6 + (i % 5) * 0.15
          dy = 0.4 + (j % 3) * 0.1
          d2 = dx * dx + dy * dy
        }
        const d = Math.sqrt(d2)
        const force = (ideal * ideal) / d
        const ux = (dx / d) * force
        const uy = (dy / d) * force
        dispX[i] += ux
        dispY[i] += uy
        dispX[j] -= ux
        dispY[j] -= uy
      }
    }

    for (const link of edges) {
      const dx = xs[link.s] - xs[link.t]
      const dy = ys[link.s] - ys[link.t]
      const d = Math.hypot(dx, dy) || 1
      const weight = link.kind === 'contains' ? 1.3 : link.kind === 'prerequisite' ? 0.95 : 0.4
      const target = link.kind === 'related' ? ideal * 1.3 : ideal * 0.85
      const force = ((d - target) * 0.5 * weight) / d
      dispX[link.s] -= dx * force
      dispY[link.s] -= dy * force
      dispX[link.t] += dx * force
      dispY[link.t] += dy * force
    }

    const padX = w * 0.05
    const padY = h * 0.05
    for (let i = 0; i < n; i++) {
      const center = centers[columnOf(nodes[i])]
      dispX[i] += (center.x - xs[i]) * 0.3
      dispY[i] += (center.y - ys[i]) * 0.3
      dispX[i] += (w / 2 - xs[i]) * 0.03
      dispY[i] += (h / 2 - ys[i]) * 0.03
      if (xs[i] < padX) dispX[i] += (padX - xs[i]) * 0.9
      if (xs[i] > w - padX) dispX[i] -= (xs[i] - (w - padX)) * 0.9
      if (ys[i] < padY) dispY[i] += (padY - ys[i]) * 0.9
      if (ys[i] > h - padY) dispY[i] -= (ys[i] - (h - padY)) * 0.9
    }

    for (let i = 0; i < n; i++) {
      const length = Math.hypot(dispX[i], dispY[i]) || 1
      const step = Math.min(length, temperature)
      xs[i] += (dispX[i] / length) * step
      ys[i] += (dispY[i] / length) * step
    }
  }

  const fit = () => {
    let minX = Infinity
    let maxX = -Infinity
    let minY = Infinity
    let maxY = -Infinity
    for (let i = 0; i < n; i++) {
      minX = Math.min(minX, xs[i] - radius[nodes[i].id])
      maxX = Math.max(maxX, xs[i] + radius[nodes[i].id])
      minY = Math.min(minY, ys[i] - radius[nodes[i].id])
      maxY = Math.max(maxY, ys[i] + radius[nodes[i].id])
    }
    const scale = Math.min(boxW / Math.max(1, maxX - minX), boxH / Math.max(1, maxY - minY))
    const cx = (minX + maxX) / 2
    const cy = (minY + maxY) / 2
    for (let i = 0; i < n; i++) {
      xs[i] = (xs[i] - cx) * scale
      ys[i] = (ys[i] - cy) * scale
    }
  }

  fit()
  for (let pass = 0; pass < 28; pass++) {
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        let dx = xs[i] - xs[j]
        let dy = ys[i] - ys[j]
        let d = Math.hypot(dx, dy)
        const min = radius[nodes[i].id] + radius[nodes[j].id] + 9
        if (d >= min) continue
        if (d < 0.01) {
          dx = 0.6
          dy = 0.4
          d = 0.72
        }
        const push = (min - d) / 2 + 0.2
        xs[i] += (dx / d) * push
        ys[i] += (dy / d) * push
        xs[j] -= (dx / d) * push
        ys[j] -= (dy / d) * push
      }
    }
  }
  fit()

  const positions: Record<string, [number, number]> = {}
  nodes.forEach((node, i) => {
    positions[node.id] = [xs[i], ys[i]]
  })
  geometryCache = { key, w, h, positions, radius }
  return geometryCache
}

function computeLayout(fontSize: number, labelCap: number, labelOrder: string[]): Layout {
  const geom = computeGeometry()
  const nodes = props.nodes
  if (!nodes.length) return { positions: {}, radius: {}, labels: {} }

  const { w, h, positions, radius } = geom
  const byId = new Map(nodes.map((node) => [node.id, node]))

  const labels: Record<string, LabelPlacement> = {}
  const placed: { x0: number; y0: number; x1: number; y1: number }[] = []
  const lineH = fontSize * 1.32
  const overlapsLabel = (rect: { x0: number; y0: number; x1: number; y1: number }) =>
    placed.some((other) => !(rect.x1 < other.x0 || rect.x0 > other.x1 || rect.y1 < other.y0 || rect.y0 > other.y1))
  const overlapsNode = (rect: { x0: number; y0: number; x1: number; y1: number }) =>
    nodes.some((node) => {
      const pos = positions[node.id] ?? [0, 0]
      const cx = Math.min(Math.max(pos[0] + w / 2, rect.x0), rect.x1)
      const cy = Math.min(Math.max(pos[1] + h / 2, rect.y0), rect.y1)
      return Math.hypot(pos[0] + w / 2 - cx, pos[1] + h / 2 - cy) < (radius[node.id] ?? 10) + 2.5
    })

  for (const id of labelOrder) {
    const node = byId.get(id)
    const pos = positions[id]
    if (!node || !pos) continue
    const ax = pos[0] + w / 2
    const ay = pos[1] + h / 2
    const r = radius[id] ?? 10
    const width = Math.min(measure(node.name, fontSize), labelCap)
    const candidates: { pos: LabelPos; x0: number; y0: number }[] =
      ax > w * 0.72
        ? [
            { pos: 'left', x0: ax - r - 5 - width, y0: ay - lineH / 2 },
            { pos: 'top', x0: ax - width / 2, y0: ay - r - 5 - lineH },
            { pos: 'bottom', x0: ax - width / 2, y0: ay + r + 5 },
            { pos: 'right', x0: ax + r + 5, y0: ay - lineH / 2 },
          ]
        : [
            { pos: 'right', x0: ax + r + 5, y0: ay - lineH / 2 },
            { pos: 'left', x0: ax - r - 5 - width, y0: ay - lineH / 2 },
            { pos: 'top', x0: ax - width / 2, y0: ay - r - 5 - lineH },
            { pos: 'bottom', x0: ax - width / 2, y0: ay + r + 5 },
          ]
    let done = false
    for (const cand of candidates) {
      const rect = { x0: cand.x0, y0: cand.y0, x1: cand.x0 + width, y1: cand.y0 + lineH }
      if (rect.x0 < 3 || rect.x1 > w - 3 || rect.y0 < 3 || rect.y1 > h - 3) continue
      if (overlapsLabel(rect) || overlapsNode(rect)) continue
      placed.push(rect)
      labels[id] = { show: true, pos: cand.pos }
      done = true
      break
    }
    if (!done) {
      const force = id === props.selectedId
      const fallbackPos: LabelPos = ax > w * 0.72 ? 'left' : 'right'
      labels[id] = { show: force, pos: fallbackPos }
      if (force) {
        const x0 = fallbackPos === 'left' ? ax - r - 5 - width : ax + r + 5
        placed.push({ x0, y0: ay - lineH / 2, x1: x0 + width, y1: ay + lineH / 2 })
      }
    }
  }

  return { positions, radius, labels }
}

function buildOption(preserveView = false) {
  const t = theme.value
  const dark = isDark.value || Boolean(props.forceDark)
  const compact = (size.value.w || 900) < 620
  const fontSize = compact ? 9.5 : 10.5
  const labelCap = compact ? 84 : 100

  // 节点数 <= 20（如筛选到单章）时放开常驻标签上限，避免视野很空却只标 4 个点
  const perLaneLimit = props.nodes.length <= 20 ? (compact ? 10 : 20) : compact ? 2 : 4
  const labelled: GraphNodeView[] = []
  const perLane: Record<number, GraphNodeView[]> = {}
  for (const node of props.nodes) {
    const key = Math.min(laneCount.value - 1, Math.max(0, Number(node.category) || 0))
    ;(perLane[key] ??= []).push(node)
  }
  for (const list of Object.values(perLane)) {
    labelled.push(...[...list].sort((a, b) => (b.value ?? 0) - (a.value ?? 0)).slice(0, perLaneLimit))
  }
  const labelOrder = labelled
    .sort((a, b) => (b.value ?? 0) - (a.value ?? 0))
    .map((node) => node.id)
  if (props.selectedId) labelOrder.unshift(props.selectedId)

  const layout = computeLayout(fontSize, labelCap, labelOrder)

  let savedZoom = 1
  let savedCenter: [number, number] | undefined
  if (preserveView && chart) {
    const prev = chart.getOption() as { series?: { zoom?: number; center?: [number, number] }[] }
    const s0 = prev?.series?.[0]
    if (typeof s0?.zoom === 'number') savedZoom = s0.zoom
    if (Array.isArray(s0?.center) && s0.center.length === 2) savedCenter = s0.center
  } else {
    currentZoom.value = 1
  }

  return {
    backgroundColor: 'transparent',
    animationDuration: 420,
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
        const kind = node?.node_kind ?? 'concept'
        const questionCount = node?.question_count ?? 0
        const state =
          kind !== 'concept'
            ? NODE_KIND_LABEL[kind] ?? '主题'
            : questionCount > 0
              ? masteryLabel[masteryOf(id)]
              : '暂无配题'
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
        // 开启自由缩放和平移，并配合缓存几何坐标与缩放保留，点击节点不会弹回原位
        roam: true,
        draggable: false,
        cursor: 'pointer',
        categories: props.categories,
        zoom: savedZoom,
        ...(savedCenter ? { center: savedCenter } : {}),
        scaleLimit: { min: 0.55, max: 3 },
        data: props.nodes.map((node) => {
          const position = layout.positions[node.id] ?? [0, 0]
          const active = !focus.value || focus.value.has(node.id)
          const isSelected = node.id === props.selectedId
          const kind = node.node_kind ?? 'concept'
          const questionCount = node.question_count ?? 0
          const trackable = kind === 'concept' && questionCount > 0
          const mastery = trackable ? masteryOf(node.id) : 'new'
          const tone = CHAPTER_TONES[Math.min(laneCount.value - 1, Math.max(0, Number(node.category) || 0)) % CHAPTER_TONES.length]
          const ring = trackable
            ? mastery === 'new'
              ? dark
                ? '#535D70'
                : MASTERY_RING.new
              : MASTERY_RING[mastery]
            : ''
          const radius = layout.radius[node.id] ?? 12
          const borderColor = isSelected ? (trackable && mastery !== 'new' ? ring : t.accent) : ring
          return {
            id: node.id,
            name: node.name,
            value: node.value,
            category: node.category,
            x: position[0],
            y: position[1],
            symbol: NODE_SYMBOL[kind] ?? 'circle',
            symbolSize: radius * 2,
            itemStyle: {
              color: {
                type: 'radial',
                x: 0.38,
                y: 0.3,
                r: 0.82,
                colorStops: dark
                  ? [
                      { offset: 0, color: tint(tone, 0.1) },
                      { offset: 1, color: shade(tone, 0.46) },
                    ]
                  : [
                      { offset: 0, color: tint(tone, 0.16) },
                      { offset: 1, color: shade(tone, 0.28) },
                    ],
              },
              borderColor,
              borderWidth: isSelected ? 3.4 : trackable ? (mastery === 'new' ? 1.5 : 2.3) : 0,
              shadowBlur: isSelected ? 22 : trackable && mastery === 'weak' ? 13 : 0,
              shadowColor: isSelected ? 'rgba(47,107,255,0.5)' : 'rgba(226,98,43,0.45)',
              opacity: active ? 1 : 0.62,
            },
            label: {
              show: layout.labels[node.id]?.show ?? false,
              position: layout.labels[node.id]?.pos ?? 'right',
              distance: 5,
              fontSize,
              fontWeight: isSelected ? 600 : 450,
              color: t.label,
              opacity: active ? 1 : 0.55,
              // 白色描边把字从连线上"抠"出来，网状里也不会被线压住
              textBorderColor: t.halo,
              textBorderWidth: 3,
              formatter: () => clipLabel(node.name, labelCap, fontSize),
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
            symbolSize: kind === 'prerequisite' ? 5 : 0,
            lineStyle: {
              color: adjacent ? t.accent : t.edges[kind],
              width: adjacent ? 1.9 : kind === 'prerequisite' ? 1.35 : 1.05,
              type: kind === 'contains' ? [3, 3] : 'solid',
              curveness: kind === 'related' ? 0.22 : 0.15,
              opacity: adjacent ? 0.95 : dimmed ? 0.3 : kind === 'related' ? 0.5 : 0.72,
            },
          }
        }),
        lineStyle: { curveness: 0.16 },
        layoutAnimation: false,
        emphasis: {
          scale: 1.12,
          itemStyle: { borderColor: t.accent, borderWidth: 2.6, shadowBlur: 20, shadowColor: 'rgba(47,107,255,0.34)' },
          lineStyle: { width: 2, opacity: 1, color: t.accent },
          label: { show: true, fontWeight: 600, color: t.label, textBorderColor: t.halo, textBorderWidth: 3 },
        },
        // 标签位置在 computeLayout 里已经避让好了，这里不再让 ECharts 二次裁剪
        labelLayout: { hideOverlap: false },
        edgeLabel: { show: false },
      },
    ],
  }
}

function redraw(preserveView = true) {
  if (!chart) return
  chart.setOption(buildOption(preserveView), true)
}

function zoomBy(factor: number) {
  if (!chart) return
  const prev = chart.getOption() as { series?: { zoom?: number }[] }
  const cur = typeof prev?.series?.[0]?.zoom === 'number' ? prev.series[0].zoom : currentZoom.value
  const next = Math.min(3, Math.max(0.55, Number((cur * factor).toFixed(2))))
  currentZoom.value = next
  chart.setOption({ series: [{ zoom: next }] })
}

function resetView() {
  if (!chart) return
  currentZoom.value = 1
  redraw(false)
}

onMounted(() => {
  if (!el.value) return
  size.value = { w: el.value.clientWidth, h: el.value.clientHeight }
  chart = init(el.value)
  chart.setOption(buildOption(false))
  chart.on('click', (params) => {
    const p = params as unknown as { dataType?: string; data?: { id?: string } }
    if (p.dataType === 'node' && p.data?.id) emit('select', p.data.id)
  })
  chart.on('graphroam', (params) => {
    const p = params as unknown as { zoom?: number }
    if (typeof p.zoom === 'number') {
      currentZoom.value = Math.min(3, Math.max(0.55, currentZoom.value * p.zoom))
    }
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
      redraw(false)
    })
  })
  observer.observe(el.value)
})

watch(
  () => props.selectedId,
  () => redraw(true),
)

watch(
  () => [props.nodes, props.links] as const,
  () => redraw(false),
)

watch(
  () => props.mastery,
  () => redraw(true),
)

watch([isDark, () => props.forceDark], () => redraw(true))

onBeforeUnmount(() => {
  if (rafId) cancelAnimationFrame(rafId)
  observer?.disconnect()
  chart?.dispose()
  chart = null
})
</script>

<template>
  <div class="relative h-full w-full">
    <div ref="el" class="h-full w-full" />
    <div
      class="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-full border border-line bg-surface/85 p-1 text-subink shadow-[0_8px_24px_-16px_rgba(16,24,40,0.28)] backdrop-blur-xl"
    >
      <button
        type="button"
        aria-label="放大图谱"
        title="放大（也可滚轮缩放）"
        class="grid h-6 w-6 place-items-center rounded-full transition-colors hover:bg-tint hover:text-ink"
        @click="zoomBy(1.25)"
      >
        <Plus :size="12" />
      </button>
      <button
        type="button"
        aria-label="缩小图谱"
        title="缩小"
        class="grid h-6 w-6 place-items-center rounded-full transition-colors hover:bg-tint hover:text-ink"
        @click="zoomBy(0.8)"
      >
        <Minus :size="12" />
      </button>
      <button
        type="button"
        aria-label="重置视图"
        title="重置缩放与位置"
        class="grid h-6 w-6 place-items-center rounded-full transition-colors hover:bg-tint hover:text-ink"
        @click="resetView"
      >
        <RotateCcw :size="11" />
      </button>
    </div>
  </div>
</template>
