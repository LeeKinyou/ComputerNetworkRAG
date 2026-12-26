/** 课程图谱、掌握度与问答工作台共用类型和显示字典（取代早期静态 mock 定义）。 */

export type Mastery = 'mastered' | 'normal' | 'weak' | 'new'
export type TaskStatus = 'running' | 'waiting_approval' | 'done' | 'failed'
export type TaskMode = 'rag' | 'agent'
export type ArtifactKind = 'calc' | 'answer' | 'table' | 'note' | 'quiz' | 'graph'

export interface GraphNode {
  id: string
  name: string
  category: number
  value: number
  desc: string
  refs: string[]
}

export interface GraphLink {
  source: string
  target: string
  kind: 'prerequisite' | 'contains' | 'related'
}

export interface TaskStep {
  id: string
  kind: 'thought' | 'action' | 'observation' | 'approval'
  title: string
  detail?: string
  ms?: number
  status?: 'ok' | 'pending' | 'failed'
}

export interface PlanItem {
  id: string
  label: string
  state: 'done' | 'active' | 'todo'
}

export interface Artifact {
  id: string
  kind: ArtifactKind
  title: string
  summary: string
  meta?: string
  taskId?: string
  createdAt: string
}

export interface SourceRef {
  id: string
  chunkId: string
  documentId?: string
  doc: string
  locator: string
  score: number
  text: string
  carriedOver?: boolean
}

export interface PendingApproval {
  input_id: string
  kind: string
  prompt: string
  tool_call_id?: string
}

export interface CalcCard {
  ip: string
  prefix: number
  network_address: string
  broadcast_address: string
  first_host: string
  last_host: string
  usable_host_count: number
  block_size: number
}

export const masteryLabel: Record<Mastery, string> = {
  mastered: '已掌握',
  normal: '一般',
  weak: '薄弱',
  new: '未练',
}

export const artifactLabel: Record<ArtifactKind, string> = {
  calc: '计算卡',
  answer: '答案卡',
  table: '对比表',
  note: '笔记',
  quiz: '练习',
  graph: '图谱快照',
}
