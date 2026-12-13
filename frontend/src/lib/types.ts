export type Role = "admin" | "viewer";
export type User = { id: string; email: string; role: Role; last_login_at?: string | null };

export type Employee = {
  id: string; employee_code: string; full_name: string; email?: string | null; phone?: string | null;
  department_id?: number | null; department?: string | null; designation?: string | null;
  shift_id?: number | null; shift?: string | null; status: "active" | "inactive";
  profile_photo_url?: string | null; notes?: string | null; created_at?: string; updated_at?: string;
  face_count?: number | null; last_seen?: string | null;
};

export type Face = {
  id: string; source: string; quality: number; is_active: boolean; created_at?: string;
  image_url?: string | null; crop_url?: string | null; models: string[];
};

export type CameraHealth = {
  state: string; engine_online?: boolean; fps_in?: number; fps_proc?: number; frame_age_s?: number | null;
  reconnects?: number; dropped_pct?: number; decode_errors?: number; width?: number; height?: number;
  codec?: string; error?: string | null; motion?: boolean; tracks?: number; decode?: "keyframes" | "all"; detect_ms?: number;
};

export type Camera = {
  id: number; name: string; location?: string | null; direction: "in" | "out" | "both";
  roi?: number[][] | null; enabled: boolean; main_url_masked?: string; sub_url_masked?: string | null;
  has_sub: boolean; main_path: string; sub_path?: string | null; health: CameraHealth; events?: number | null;
};

export type EventRow = {
  id: number; camera_id: number; camera?: string | null; employee_id?: string | null;
  employee_name?: string | null; employee_code?: string | null; decision: "recognized" | "unknown";
  score?: number | null; first_seen_at: string; decided_at: string; embeds_used: number;
  snapshot_url?: string | null; is_duplicate: boolean; time_to_id_s?: number;
};

export type Department = { id: number; name: string };
export type Shift = { id: number; name: string; start_time: string; end_time: string; grace_minutes: number; night?: boolean };

export type EngineStatus = {
  ts: number; online?: boolean; age_s?: number; device: string; profile: string; layout: string;
  providers?: Record<string, string[]>; models?: Record<string, string | null>;
  cameras: Record<string, CameraHealth & { name?: string; restarts?: number }>;
  cameras_live: number; cameras_total: number; queue_depth: number; recognizer?: Record<string, any>;
  process_cpu_pct?: number; cpu_cores_used?: number; uptime_s?: number;
  gpu?: { name: string; util_pct: number; mem_used_mb: number; mem_total_mb: number } | null;
};

export type OverlayTrack = { id: string; box: [number, number, number, number]; state: "pending" | "known" | "unknown"; label: string; score?: number | null };
export type OverlayMsg = { ts: number; camera_id: number; tracks: OverlayTrack[] };

export type FeedMsg = {
  event_id: number; camera_id: number; camera?: string; employee_id?: string | null; employee_name?: string | null;
  employee_code?: string | null; decision: "recognized" | "unknown"; score: number; embeds_used: number;
  snapshot_url?: string | null; decided_at: string; first_seen_at?: string; time_to_id_s?: number;
};
