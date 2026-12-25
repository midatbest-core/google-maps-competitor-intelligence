import axios from 'axios';

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL || import.meta.env.VITE_API_BASE_URL || '/api', // Use env var if available, else fallback to proxy
});

api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response && error.response.status === 401) {
      const url = error.config?.url || '';
      if (!url.includes('/auth/login') && !url.includes('/auth/register')) {
        localStorage.removeItem('token');
        if (window.location.pathname !== '/login') {
          window.location.href = '/login';
        }
      }
    }
    return Promise.reject(error);
  }
);

// --- Projects ---------------------------------------------------------------

export interface Project {
  id: string;
  name: string;
  description?: string | null;
  own_business_id?: string | null;
}

export interface ProjectSummary {
  project: Project;
  competitor_count: number;
  post_count: number;
  review_count: number;
  generated_content_count: number;
  intelligence_count: number;
  latest_scrape?: string | null;
  latest_scrape_status?: string | null;
  latest_scrape_at: string | null;
  discovery_count: number;
}

export const getProjects = () => api.get<Project[]>('/projects', { params: { limit: 500 } });
export const createProject = (data: { name: string; description?: string }) => api.post<Project>('/projects', data);
export const updateProject = (id: string, data: { name?: string; description?: string | null; own_business_id?: string | null }) =>
  api.patch<Project>(`/projects/${id}`, data);
export const deleteProject = (id: string) => api.delete(`/projects/${id}`);
export const getProjectSummary = (id: string) => api.get<ProjectSummary>(`/projects/${id}/summary`);

/** Collections, analysis and drafts wait while the background worker is away. */
export const getWorker = () => api.get<{ worker: 'running' | 'not running' }>('/health/worker');

// --- Competitors ------------------------------------------------------------

export interface BusinessProfile {
  id: string;
  business_name: string;
  google_maps_url?: string | null;
  address?: string | null;
  category?: string | null;
  rating?: number | null;
  review_count?: number | null;
  phone?: string | null;
  website?: string | null;
}

export interface Competitor {
  id: string;
  project_id: string;
  business_id: string;
  is_active: boolean;
  business?: BusinessProfile | null;
}

export const getProjectCompetitors = (projectId: string) => api.get<Competitor[]>(`/projects/${projectId}/competitors`);
export const addDirectCompetitor = (projectId: string, data: { business_name: string; source_url?: string; address?: string }) =>
  api.post<Competitor>(`/projects/${projectId}/competitors/direct`, data);
export const deleteProjectCompetitor = (projectId: string, competitorId: string) =>
  api.delete(`/projects/${projectId}/competitors/${competitorId}`);

// --- Discovery --------------------------------------------------------------

export interface DiscoveryRun {
  id: string;
  query?: string | null;
  location?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  radius?: number | null;
  status: 'QUEUED' | 'RUNNING' | 'SUCCESS' | 'FAILED';
  started_at?: string | null;
  completed_at?: string | null;
  total_candidates: number;
  duplicates_skipped: number;
  outside_radius: number;
  closed_skipped: number;
  max_results?: number | null;
  more_available: boolean;
  error_message?: string | null;
}

export interface DiscoveryRequest {
  query: string;
  location?: string;
  latitude?: number;
  longitude?: number;
  radius: number;
  max_results: number;
}

export interface DiscoveryCandidate {
  id: string;
  discovery_run_id: string;
  source_url?: string | null;
  business_name: string;
  category?: string | null;
  address?: string | null;
  rating?: number | null;
  review_count?: number | null;
  website?: string | null;
  status: 'NEW' | 'SELECTED' | 'ALREADY_COMPETITOR' | 'REJECTED' | 'OWN_BUSINESS';
  relevance_score?: number | null;
  distance_km?: number | null;
}

const candidates = (projectId: string) => `/projects/${projectId}/discovery-candidates`;
export const startDiscovery = (projectId: string, data: DiscoveryRequest) => api.post<DiscoveryRun>(`/projects/${projectId}/discovery`, data);
export const getDiscoveryRuns = (projectId: string) => api.get<DiscoveryRun[]>(`/projects/${projectId}/discovery-runs`);
export const resumeDiscovery = (projectId: string, runId: string) => api.post<DiscoveryRun>(`/projects/${projectId}/discovery-runs/${runId}/resume`);
export const getDiscoveryCandidates = (projectId: string) =>
  api.get<DiscoveryCandidate[]>(candidates(projectId), { params: { limit: 500 } });
export const bulkSelectCandidates = (projectId: string, ids: string[]) => api.post<Competitor[]>(`${candidates(projectId)}/bulk-select`, { candidate_ids: ids });
export const bulkRejectCandidates = (projectId: string, ids: string[]) => api.post(`${candidates(projectId)}/bulk-reject`, { candidate_ids: ids });
export const unselectCandidate = (projectId: string, id: string) => api.post(`${candidates(projectId)}/${id}/unselect`);

// --- Collection -------------------------------------------------------------

export interface ScrapeRunCompetitor {
  id: string;
  business_id: string;
  business?: { id: string; business_name: string } | null;
  status: string;
  posts_discovered: number;
  new_posts: number;
  duplicates_skipped: number;
  posts_failed: number;
  reason_code?: string | null;
  review_status?: string | null;
  reviews_discovered: number;
  new_reviews: number;
  review_error?: string | null;
  error_message?: string | null;
}

export interface ScrapeRun {
  id: string;
  run_number?: number | null;
  start_time?: string | null;
  end_time?: string | null;
  status: string;
  competitors_attempted: number;
  competitors_succeeded: number;
  competitors_failed: number;
  competitor_runs?: ScrapeRunCompetitor[] | null;
  total_competitors?: number | null;
  competitors_completed?: number | null;
  currently_processing_name?: string | null;
  estimated_remaining_formatted?: string | null;
}

export const ACTIVE_RUN = ['QUEUED', 'RUNNING', 'RETRYING'];
export const startScrape = (projectId: string) => api.post<ScrapeRun>(`/projects/${projectId}/scrape`);
export const getScrapeRuns = (projectId: string) => api.get<ScrapeRun[]>(`/projects/${projectId}/scrape-runs`);
export const getScrapeRun = (runId: string) => api.get<ScrapeRun>(`/scrape-runs/${runId}`);
export const resumeScrapeRun = (runId: string) => api.post<ScrapeRun>(`/scrape-runs/${runId}/resume`);
export const cancelScrapeRun = (runId: string) => api.post<ScrapeRun>(`/scrape-runs/${runId}/cancel`);
export const deleteScrapeRun = (projectId: string, runId: string) => api.delete(`/projects/${projectId}/scrape-runs/${runId}`);

// --- Posts ------------------------------------------------------------------

export interface Post {
  id: string;
  business_id: string;
  business: { id: string; business_name: string };
  source_url?: string | null;
  text_content?: string | null;
  published_date?: string | null;
  published_precision?: string | null;
  scraped_date: string;
  /** Only this workspace sees it, and may delete it. */
  added_by_hand: boolean;
  analysis?: {
    topic?: string | null;
    keywords: string[];
    content_type?: string | null;
    cta_type?: string | null;
    offer_or_promotion?: string | null;
    summary?: string | null;
  } | null;
  media: { id: string; media_url?: string | null }[];
}

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}

export interface SimilarPosts {
  available: boolean;
  items: { id: string; business_name: string; text_content?: string | null; published_date?: string | null; source_url?: string | null; similarity: number }[];
}

export type Params = Record<string, string | number | boolean | undefined>;
export const getProjectPosts = (projectId: string, params?: Params) => api.get<Paged<Post>>(`/projects/${projectId}/posts`, { params });
export const getProjectPost = (projectId: string, postId: string) => api.get<Post>(`/projects/${projectId}/posts/${postId}`);
export const addPost = (projectId: string, data: { business_id: string; text: string; published_date: string | null }) =>
  api.post<Post>(`/projects/${projectId}/posts`, data);
export const deletePost = (projectId: string, postId: string) => api.delete(`/projects/${projectId}/posts/${postId}`);
export const getSimilarPosts = (projectId: string, postId: string) => api.get<SimilarPosts>(`/projects/${projectId}/posts/${postId}/similar`);
export const analyzeRemainingPosts = (projectId: string) => api.post<{ queued: number }>(`/projects/${projectId}/analysis`);

// --- Comparison -------------------------------------------------------------

export interface Comparison {
  competitor_frequency: number;
  project_frequency: number;
  competitor_count: number;
  competitors_compared: number;
  competitor_names: string[];
  competitor_share: number;
  own_share: number | null;
  gap_score: number;
  /** False when a compared business has too few posts for percentages to mean anything. */
  share_reliable: boolean;
  confidence: 'strong' | 'moderate' | 'weak';
  evidence_post_ids: string[];
}

export interface Activity {
  business_id: string;
  business_name: string;
  is_own: boolean;
  partial: boolean;
  count: number;
  analyzed: number;
  undated: number;
  last_post_at: string | null;
  days_since_last_post: number | null;
  posts_per_week: number | null;
}

export interface Analytics {
  coverage: {
    days: number | null;
    posts: number;
    posts_analyzed: number;
    posts_image_only: number;
    own_posts: number;
    own_posts_analyzed: number;
    competitors: number;
    competitors_with_posts: number;
    last_collected_at: string | null;
    warnings: string[];
  };
  topics: { topic: string; count: number }[];
  publishing_patterns: { posts_per_competitor: Activity[] };
  timeline: { unit: 'week' | 'month'; periods: { start: string; counts: Record<string, number> }[]; too_vague: number };
  matrix: { topics: string[]; rows: { business_id: string; business_name: string; is_own: boolean; analyzed: number; shares: (number | null)[]; counts: number[] }[]; share_reliable: boolean };
  detailed_topic_gaps: (Comparison & { topic: string })[];
  detailed_keyword_gaps: (Comparison & { keyword: string })[];
  detailed_content_type_gaps: (Comparison & { content_type: string })[];
  calls_to_action: (Comparison & { label: string })[];
  offers: (Comparison & { label: string })[];
}

export interface Changes {
  days: number;
  businesses: { business_id: string; business_name: string; is_own: boolean; comparable: boolean; before: number | null; after: number }[];
  topics: { topic: string; before: number; after: number; before_share: number; after_share: number; change: number; evidence_post_ids: string[] }[];
  posts_before: number;
  posts_after: number;
  enough_data: boolean;
}

export const getAnalytics = (projectId: string, days?: number) => api.get<Analytics>(`/projects/${projectId}/analytics/summary`, { params: { days } });
export const getChanges = (projectId: string, days: number) => api.get<Changes>(`/projects/${projectId}/analytics/changes`, { params: { days } });

// --- Content ----------------------------------------------------------------

export interface GenerationRequest {
  generation_type: 'IDEA' | 'FULL';
  workflow_mode: 'MARKETING_OPPORTUNITIES' | 'CREATE_CONTENT';
  topic?: string;
  content_type?: string;
  keywords?: string[];
  campaign_context?: string;
  context_type?: string;
  context_value?: string;
  context_generation_id?: string;
}

export interface Draft {
  id: string;
  generation_type: 'IDEA' | 'FULL';
  topic?: string | null;
  generated_idea?: string | null;
  full_copy?: string | null;
  cta?: string | null;
  image_concept?: string | null;
  content_type?: string | null;
  status: 'QUEUED' | 'RUNNING' | 'SUCCESS' | 'FAILED' | 'REJECTED_DUPLICATE';
  error_message?: string | null;
  created_at: string;
  source_context?: {
    workflow_mode?: string;
    rationale?: string;
    title?: string;
    check_before_publishing?: string[];
    too_long?: boolean;
    evidence?: { post_ids?: string[] };
  } | null;
}

export interface PostSource { id: string; business_name: string; summary: string }

export const startGeneration = (projectId: string, data: GenerationRequest) => api.post<Draft[]>(`/projects/${projectId}/content/generate`, data);
export const regenerateContent = (projectId: string, id: string, reason: string) =>
  api.post<Draft>(`/projects/${projectId}/content/${id}/regenerate`, { regeneration_reason: reason || undefined });
export const retryGeneration = (projectId: string, id: string) => api.post<Draft>(`/projects/${projectId}/content/${id}/retry`);
export const getDrafts = (projectId: string, limit: number) => api.get<Draft[]>(`/projects/${projectId}/content`, { params: { limit } });
export const getPostSources = (projectId: string) => api.get<PostSource[]>(`/projects/${projectId}/content/intelligence/posts`);

// --- Reviews ----------------------------------------------------------------

export interface Review {
  id: string;
  business_name?: string | null;
  source: string;
  author_name?: string | null;
  rating?: number | null;
  text?: string | null;
  published_at?: string | null;
  relative_time_description?: string | null;
  response_text?: string | null;
}

export interface ReviewAnalysis {
  reviews_analyzed_count: number;
  positive_percentage?: number | null;
  neutral_percentage?: number | null;
  negative_percentage?: number | null;
  average_rating?: number | null;
  praise_themes?: string[] | null;
  complaint_themes?: string[] | null;
  customer_needs?: string[] | null;
  recommended_actions?: string[] | null;
  evidence?: {
    reviews: { ref: string; rating: number | null; when: string | null }[];
    themes: Record<string, string[]>;
    total_on_google: number | null;
  } | null;
  analyzed_at: string;
}

export const getProjectReviews = (projectId: string, params?: Params) => api.get<Paged<Review>>(`/projects/${projectId}/reviews`, { params });
export const getReviewAnalysis = (projectId: string) => api.get<ReviewAnalysis | null>(`/projects/${projectId}/review-intelligence`);
export const analyzeOwnReviews = (projectId: string) => api.post<ReviewAnalysis>(`/projects/${projectId}/review-intelligence`);

// --- Reports ----------------------------------------------------------------

export interface Evidence {
  source_type: 'post' | 'review';
  source_id?: string;
  business_name?: string;
  quote_or_summary: string;
  url?: string | null;
  date?: string | null;
  rating?: number | null;
}

type Cited<T> = T & { supporting_evidence?: Evidence[] };

export interface Report {
  id: string;
  posts_analyzed: number;
  reviews_analyzed: number;
  competitors_analyzed: number;
  competitor_insights?: Cited<{
    competitor_name: string; strengths: string[]; weaknesses: string[]; customer_sentiment?: string;
    recurring_complaints: string[]; marketing_patterns: string[]; positioning: string;
  }>[] | null;
  strategic_disconnects?: Cited<{
    competitor_name: string; advertised_promise: string; customer_reality: string; opportunity: string; recommended_action: string;
  }>[] | null;
  // Reports from before evidence was required hold plain sentences here.
  business_opportunities?: (string | Cited<{ opportunity: string }>)[] | null;
  actionable_recommendations?: Cited<{
    title: string; description: string; category: string; rationale: string; priority: 'HIGH' | 'MEDIUM' | 'LOW';
  }>[] | null;
  content_ideas?: Cited<{
    title: string; hook: string; angle: string; suggested_format: string; target_audience: string; evidence_backed_reason: string;
  }>[] | null;
  coverage?: { warnings: string[] } | null;
  status: 'COMPLETED' | 'FAILED';
  error_message?: string | null;
  created_at: string;
}

export const createReport = (projectId: string) => api.post<Report>(`/projects/${projectId}/intelligence/analyze`);
export const getReports = (projectId: string) => api.get<Report[]>(`/projects/${projectId}/intelligence/history`, { params: { limit: 20 } });

// --- Demo sign-in -----------------------------------------------------------

export const getDemoStatus = () => api.get<{ enabled: boolean; email?: string }>('/auth/demo-status');
export const demoLogin = () => api.post<{ access_token: string; token_type: string }>('/auth/demo-login');

export default api;
