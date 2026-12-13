"""Unknown faces: link to the nearest unknown from the last 24 h scoring >= 0.5 (same
cluster_id), or start a new cluster. pgvector, once per unknown pass (never in the live loop)."""
from __future__ import annotations

from datetime import datetime

import numpy as np

NEAREST = """
SELECT coalesce(cluster_id, id), 1 - (embedding <=> %s::vector) AS score
FROM unknown_faces
WHERE model_name = %s AND seen_at > %s - interval '24 hours' AND status <> 'dismissed'
ORDER BY embedding <=> %s::vector
LIMIT 1
"""


def _lit(v: np.ndarray) -> str:
    return "[" + ",".join(f"{float(x):.7f}" for x in v) + "]"


def link_cluster(conn, event_id: int | None, camera_id: int, model_name: str, emb: np.ndarray,
                 crop_path: str, quality: float, seen_at: datetime, min_score: float = 0.5) -> tuple[int, int]:
    """Insert one unknown_faces row; returns (row id, cluster id)."""
    q = _lit(emb)
    row = conn.execute(NEAREST, (q, model_name, seen_at, q)).fetchone()
    cluster = int(row[0]) if row and row[1] is not None and float(row[1]) >= min_score else None
    uid = conn.execute(
        "INSERT INTO unknown_faces (event_id, camera_id, cluster_id, model_name, embedding, crop_path, quality, seen_at) "
        "VALUES (%s,%s,%s,%s,%s::vector,%s,%s,%s) RETURNING id",
        (event_id, camera_id, cluster, model_name, q, crop_path, float(quality), seen_at)).fetchone()[0]
    if cluster is None:
        cluster = int(uid)
        conn.execute("UPDATE unknown_faces SET cluster_id = %s WHERE id = %s", (cluster, uid))
    return int(uid), cluster
