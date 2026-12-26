/** 后端接口客户端：统一错误体、JSON 请求与 SSE 事件解析。 */

export interface ApiErrorBody {
  error: { code: string; message: string; request_id?: string; details?: unknown }
}

export class ApiError extends Error {
  code: string
  status: number

  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

export interface AnalyticsOverview {
  questions: number
  questions_week: number
  questions_month: number
  pending_approvals: number
  tool_calls: number
  completion_rate: number
  mode_split: { rag: number; agent: number }
  daily: { date: string; count: number }[]
  hot_questions: { question: string; count: number }[]
  chapter_focus: { label: string; value: number }[]
  top_documents: { title: string; count: number }[]
  documents: { count: number; chunks: number }
}

export interface AnalyticsConcept {
  concept_id: string
  title: string
  chapter_id: string | null
  attempts: number
  correct: number
  rate: number
  students: number
  weak_students: number
  state: 'no_data' | 'weak' | 'normal' | 'mastered'
}

export interface AnalyticsStudent {
  user_key: string
  display_name: string
  attempts: number
  correct: number
  rate: number
  questions: number
  last_at: string | null
}

export interface TrendDay {
  date: string
  attempts: number
  correct: number
  rate: number
}

export interface TrendWindow {
  attempts: number
  correct: number
  rate: number
  days: number
}

export interface LearningTrend {
  user_key: string
  days: number
  items: TrendDay[]
  this_week: TrendWindow
  last_week: TrendWindow
  rate_delta: number
  attempt_delta: number
}

export interface PracticeOption {
  key: string
  text: string
}

export interface PracticeQuestion {
  id: string
  chapter_id: string
  chapter_title: string
  concept_id: string | null
  type: 'single' | 'judge'
  stem: string
  options: PracticeOption[]
  difficulty: string
  image_url?: string | null
  reason?: string
}

export interface AttemptResult {
  attempt_id: string
  correct: boolean
  given: string
  expected: string
  explanation: string
  source: string
  stats: { total: number; correct: number; rate: number }
  dry_run?: boolean
}

export interface PendingInput {
  input_id: string
  kind: string
  prompt: string
  tool_call_id?: string
  args_hash?: string
  approve_label?: string
  reject_label?: string
}

export interface PendingRun {
  run_id: string
  session_id: string
  session_title: string
  question: string
  pending_input: PendingInput | null
  created_at: string
}

export interface PracticeAttemptRow {
  attempt_id: string
  question_id: string
  stem: string
  type: 'single' | 'judge'
  chapter_id: string
  answer: string
  expected: string
  correct: boolean
  created_at: string
}

export interface WrongBookItem {
  question_id: string
  stem: string
  type: 'single' | 'judge'
  options?: { key: string; text: string }[]
  image_url?: string | null
  concept_id: string | null
  concept_title: string
  chapter_id: string
  chapter_title: string
  wrong: number
  attempts: number
  last_answer?: string
  expected?: string
  explanation?: string
  source?: string
  last_wrong_at: string
  solved_at?: string | null
}

export interface WrongBookGroup {
  concept_id: string | null
  title: string
  chapter_title: string
  wrong: number
  items: WrongBookItem[]
}

export interface WrongBook {
  user_key: string
  unresolved: number
  solved: number
  concepts_affected: number
  groups: WrongBookGroup[]
  items: WrongBookItem[]
  solved_items?: WrongBookItem[]
}

export interface LearningTask {
  concept_id: string | null
  title: string
  chapter_id: string | null
  chapter_title: string
  state: string
  rate: number
  attempts: number
  action: 'review' | 'learn' | 'practice' | 'submit'
  reason: string
  minutes: number
  /** 作业节点：kind=assignment 时带 assignment_id 与截止时间 */
  kind?: 'concept' | 'assignment'
  assignment_id?: string | null
  due_at?: string | null
  overdue?: boolean
  priority?: number
}

export interface LearningStage {
  key: string
  title: string
  goal: string
  minutes: number
  tasks: LearningTask[]
}

export interface LearningChapter {
  chapter_id: string
  title: string
  concepts: number
  covered: number
  attempts: number
  rate: number
}

export interface PlanPreferences {
  user_key: string
  daily_minutes: number
  focus_chapter_id: string | null
  skipped_concepts: string[]
}

export interface LearningPlan {
  user_key: string
  summary: {
    weak: number
    untried: number
    mastered: number
    covered: number
    accuracy: number
    total: number
  }
  recent_attempts: number
  tasks: LearningTask[]
  chapters: LearningChapter[]
  /** 阶段化路径：本周 / 接下来；旧页面可继续只读 tasks */
  stages?: LearningStage[]
  preferences?: PlanPreferences
}

export interface SubnetDrillItem {
  id: string
  ip: string
  prefix: number
  cidr: string
  difficulty: string
  prompt: string
}

export interface SubnetDrillCheckResult {
  correct: boolean
  fields: { network: boolean; broadcast: boolean; usable: boolean }
  expected: {
    network_address: string
    broadcast_address: string
    first_host: string
    last_host: string
    usable_host_count: number
    block_size: number
    mask: string
  }
  error_type: string
  error_label: string
  explanation: string
}

export interface ErrorTypeStat {
  key: string
  label: string
  detail: string
  count: number
  pct: number
}

export interface PracticeStatsDto {
  total: number
  correct: number
  rate: number
  by_chapter: { chapter_id: string; label: string; attempts: number; correct: number; rate: number }[]
  wrong_questions: { question_id: string; stem: string; chapter_id: string; wrong_count: number }[]
  assignment_summary?: {
    submitted: number
    graded: number
    pending: number
    total_score: number
    total_max: number
    avg_rate: number
  }
}

const BASE = '/api/v2'

/** 401 时由入口层挂上「回登录页」的动作，避免 client 直接依赖 router。 */
let onUnauthorized: (() => void) | null = null

export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BASE}${path}`, {
    ...init,
    credentials: 'include',
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers ?? {}),
    },
  })
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as ApiErrorBody | null
    // 登录相关接口的 401 是业务失败，不触发全局跳转
    if (response.status === 401 && !path.startsWith('/auth/')) onUnauthorized?.()
    throw new ApiError(
      response.status,
      body?.error?.code ?? 'HTTP_ERROR',
      body?.error?.message ?? `请求失败（${response.status}）`,
    )
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
  put: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'PATCH', body: body === undefined ? undefined : JSON.stringify(body) }),
  upload: <T>(path: string, form: FormData) => request<T>(path, { method: 'POST', body: form }),
  del: <T>(path: string) => request<T>(path, { method: 'DELETE' }),
}

export interface RunEventPayload {
  run_id: string
  seq: number
  [key: string]: unknown
}

export type RunEventHandler = (type: string, payload: RunEventPayload) => void

/** 读取 SSE：按空行切分事件块，支持 after_seq 续传与 AbortSignal 取消。 */
export async function streamRunEvents(
  runId: string,
  onEvent: RunEventHandler,
  options: { afterSeq?: number; signal?: AbortSignal; userKey?: string } = {},
): Promise<void> {
  const query = new URLSearchParams({ after_seq: String(options.afterSeq ?? 0) })
  if (options.userKey) query.set('user_key', options.userKey)
  const response = await fetch(`${BASE}/runs/${runId}/events?${query.toString()}`, {
    signal: options.signal,
    credentials: 'include',
    headers: { Accept: 'text/event-stream' },
  })
  if (!response.ok || !response.body) {
    if (response.status === 401) onUnauthorized?.()
    throw new ApiError(response.status, 'SSE_FAILED', '事件流连接失败')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let index = buffer.indexOf('\n\n')
    while (index >= 0) {
      const block = buffer.slice(0, index)
      buffer = buffer.slice(index + 2)
      let event = 'message'
      let data = ''
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim()
        else if (line.startsWith('data:')) data += line.slice(5).trim()
      }
      if (data) {
        try {
          onEvent(event, JSON.parse(data) as RunEventPayload)
        } catch {
          // 单条事件解析失败不中断整条流
        }
      }
      index = buffer.indexOf('\n\n')
    }
  }
}

export interface SessionSummary {
  id: string
  course_id: string
  title: string
  created_at?: string
  run_count?: number
  last_run: { run_id: string; question: string; status: string; mode: string; created_at: string } | null
}

export interface SessionRunStepDto {
  seq: number
  type: string
  payload: RunEventPayload
}

export interface SessionRunDto extends RunDetail {
  mode: string
  created_at: string
  steps: SessionRunStepDto[]
}

export interface StudyNoteDto {
  id: string
  course_id: string
  run_id: string | null
  title: string
  content: string
  created_at: string
}

export interface RunDetail {
  run_id: string
  session_id: string
  status: string
  question: string
  answer_markdown: string
  citations: Evidence[]
  cards: Card[]
  pending_input: PendingInput | null
  error_code: string | null
  latest_seq: number
}

export interface Evidence {
  chunk_id: string
  document_id: string
  title: string
  locator: { section_path: string[]; page: number | null }
  excerpt: string
  channels: string[]
  score: number
  /** 追问时沿用上一轮引用，本轮检索未再次命中的切片 */
  carried_over?: boolean
}

export interface Card {
  type: string
  tool?: string
  title?: string
  data?: Record<string, unknown>
}

export interface PendingInput {
  input_id: string
  kind: string
  prompt: string
  tool_call_id?: string
  args_hash?: string
}

export interface DocumentSummary {
  id: string
  title: string
  filename: string
  mime: string
  size: number
  status: string
  chunk_count: number
  chapter_id: string | null
  citation_count: number
  graph_node_count?: number
  graph_topic?: string
  graph_status?: 'idle' | 'extracting' | 'ready' | 'empty' | 'unavailable' | 'failed' | string
  graph_error?: string
  created_at: string
}

export interface DocumentGraphResult {
  status: 'extracting' | 'ready' | 'empty' | 'unavailable' | 'failed'
  nodes: number
  relations: number
  topic?: string
  message?: string
}

export interface DocumentCitationHit {
  run_id: string
  session_id: string
  question: string
  created_at: string
  chunk_id: string | null
  locator: { section_path?: string[]; page?: number | null } | null
  excerpt: string | null
  score: number | null
  hit_chunks: number
}

export interface DocumentCitations {
  document_id: string
  title: string
  run_total: number
  chunk_total: number
  chunk_counts: Record<string, number>
  items: DocumentCitationHit[]
}

export type GraphNodeKind = 'module' | 'topic' | 'concept'

export interface GraphNodeDto {
  id: string
  name: string
  category: number
  desc: string
  chapter_id: string | null
  source?: 'document'
  document_id?: string
  document_topic?: string
  group?: string
  node_kind?: GraphNodeKind
  question_count?: number
}

export interface GraphLinkDto {
  source: string
  target: string
  kind: 'prerequisite' | 'contains' | 'related'
}

export interface GraphChapterDto {
  id: string
  title: string
  kind?: 'chapter' | 'document'
  group?: string
  document_id?: string
  document_topic?: string
}

export interface GraphDto {
  nodes: GraphNodeDto[]
  links: GraphLinkDto[]
  chapters: GraphChapterDto[]
}

/* ---------- 作业与批改 ---------- */

export interface RubricPoint {
  text: string
  score: number
}

export interface AssignmentItemDto {
  id: string
  ordinal: number
  type: 'short' | 'calc'
  stem: string
  score: number
  concept_id: string | null
  difficulty: string
  /** 学生视角不下发 */
  reference?: string
  rubric?: RubricPoint[]
}

export interface AssignmentRow {
  id: string
  title: string
  description: string
  chapter_id: string | null
  chapter_title: string
  due_at: string | null
  status: string
  item_count: number
  total_score: number
  source_filename: string
  /* 学生视角 */
  my_status?: 'todo' | 'submitted' | 'grading' | 'graded' | 'pending' | 'failed'
  my_score?: number | null
  my_source?: string | null
  submission_id?: string | null
  /* 教师视角 */
  submitted_count?: number
  graded_count?: number
  ungraded_count?: number
  avg_score?: number | null
}

export interface AssignmentList {
  items: AssignmentRow[]
  pending: number
}

export interface AssignmentDetail {
  id: string
  title: string
  description: string
  chapter_id: string | null
  due_at: string | null
  status: string
  total_score: number
  item_count: number
  items: AssignmentItemDto[]
  my_submission?: SubmissionDto | null
  stats?: { submitted: number; graded: number; ungraded: number; needs_review: number; avg_score: number | null }
}

export interface GradedPoint {
  point: string
  hit: boolean
  score: number
  partial?: boolean
  reason?: string
}

export interface SubmissionItemDto {
  item_id: string
  ordinal: number
  type: string
  stem: string
  concept_id?: string | null
  concept_title?: string
  answer: string
  score: number
  max_score: number
  verdict: 'correct' | 'partial' | 'wrong' | 'pending' | string
  feedback: string
  points: GradedPoint[]
  source: string
  needs_review: boolean
  image_urls?: string[]
}

/** 作答照片上传后的落点，直接拼到站点根即可展示。 */
export interface UploadedImage {
  path: string
  url: string
  size: number
}

export interface SubmissionDto {
  submission_id: string
  assignment_id: string
  user_key: string
  display_name: string
  status: string
  score: number
  max_score: number
  graded_max_score?: number
  pending_count?: number
  source: string
  overall_comment: string
  error_code: string | null
  submitted_at: string | null
  graded_at: string | null
  items: SubmissionItemDto[]
}

export interface SubmissionRow {
  submission_id: string
  user_key: string
  display_name: string
  status: string
  score: number
  max_score: number
  source: string
  needs_review_count: number
  submitted_at: string | null
  graded_at: string | null
}

export interface SubmissionRoster {
  assignment: { id: string; title: string; total_score: number; item_count: number }
  missing_students?: { user_key: string; display_name: string }[]
  items: SubmissionRow[]
}
