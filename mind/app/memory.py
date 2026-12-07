from __future__ import annotations

import json
import logging
import math
import re

import httpx

from .audit import log
from .db import Database
from .embeddings import LOCAL_DIM, cosine, embed_text, local_embed, pack, unpack
from .ids import now_ms, ulid
from .llm import async_client, post_json_with_retry

logger = logging.getLogger("mind.memory")

DAY_MS = 86_400_000
# 低于该保留率视为“已经遗忘”：短期记忆不再进入检索，随后被软删除。
FORGET_RETENTION = 0.02
# 长期记忆低于该保留率进入休眠：不再主动想起，但相关检索可唤醒。
DORMANT_RETENTION = 0.05
# 艾宾浩斯 R = exp(-Δt/S)，S 是稳定度（天）。短期初始 0.75~3 天。
SHORT_STABILITY_BASE = 0.75
SHORT_STABILITY_SPAN = 2.25
# 长期记忆按类别给不同半衰期，再按重要性拉伸。
LONG_STABILITY_BY_KIND = {
    "profile": 365.0,
    "preference": 150.0,
    "commitment": 180.0,
    "fact": 90.0,
}
MAX_STABILITY_DAYS = 3650.0
# 短期被巩固为长期后的最低稳定度。
PROMOTION_STABILITY_BASE = 60.0
PROMOTION_STABILITY_SPAN = 180.0
PROMOTION_MIN_AGE_MS = 6 * 3600 * 1000
# 短期记忆的近似重复合并阈值；长期重复在写入时由冲突校验处理。
MERGE_SIMILARITY = 0.93
# 睡眠巩固：相关短期记忆聚类后用 LLM 压成一条长期记忆。
CLUSTER_SIMILARITY = 0.68
CLUSTER_MIN_SIZE = 3
CLUSTER_MAX_PER_RUN = 3
# 记忆关联：余弦达到阈值即建立一条边，检索时允许 1 跳扩散。
LINK_SIMILARITY = 0.62
LINK_LIMIT = 4
# 写入冲突校验：候选检索阈值。
RECONCILE_SIMILARITY = 0.35

MEMORY_FIELDS = (
    "id, kind, content, created_at_ms, embedding, layer, importance, stability_days,"
    " last_access_ms, access_count, confidence, evidence_count, merge_count,"
    " dormant_at_ms, last_access_day"
)

RECONCILE_PROMPT = """你是记忆一致性检查器。给定一条新事实和若干条已有记忆，判断它们的关系。
只输出严格 JSON：{"relation":"duplicate|update|conflict|independent","target":0,"confidence":0到1}。
- duplicate：已有记忆已经表达了同一事实；
- update：新事实更新/取代已有记忆（例如换了学校、换了偏好）；
- conflict：新事实与已有记忆矛盾，且新事实更可信；
- independent：无关或可以同时成立。
target 是已有记忆的编号；independent 时可为 null。只输出 JSON，不要解释。"""

CLUSTER_SUMMARY_PROMPT = """把下面几条相关的短期记忆合并成一条长期记忆。
保留身份、稳定偏好、长期约定和关键事实；不要编造，不要保留一次性情绪。
返回严格 JSON：{"kind":"fact|preference","content":"不超过120字","importance":0到1,"confidence":0到1}。
只输出 JSON，不要解释。"""


def _row_value(row, key: str, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return default if value is None else value


def _clamp01(value, default: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return round(min(1.0, max(0.0, number)), 2)


def _json_object(raw: str) -> dict | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_reconcile(raw: str) -> tuple[str, int | None, float]:
    obj = _json_object(raw)
    if not obj:
        return "independent", None, 0.0
    relation = obj.get("relation")
    if relation not in ("duplicate", "update", "conflict", "independent"):
        relation = "independent"
    target = obj.get("target")
    try:
        target = int(target) if target is not None else None
    except (TypeError, ValueError):
        target = None
    return relation, target, _clamp01(obj.get("confidence"), 0.7)


def parse_cluster_summary(raw: str) -> dict | None:
    obj = _json_object(raw)
    if not obj:
        return None
    content = str(obj.get("content", "")).strip()[:200]
    if len(content) < 4:
        return None
    kind = obj.get("kind") if obj.get("kind") in ("fact", "preference") else "fact"
    return {
        "kind": kind,
        "content": content,
        "importance": _clamp01(obj.get("importance"), 0.7),
        "confidence": _clamp01(obj.get("confidence"), 0.7),
    }


LEX_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]")


def _lexical_tokens(text: str) -> set[str]:
    raw = text or ""
    tokens = set(LEX_RE.findall(raw.lower()))
    cjk = [ch for ch in raw if "\u4e00" <= ch <= "\u9fff"]
    tokens.update(cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1))
    return tokens


def _lexical_overlap(query: str, content: str) -> float:
    q = _lexical_tokens(query)
    if not q:
        return 0.0
    return len(q & _lexical_tokens(content)) / len(q)


def _fts_query(text: str) -> str | None:
    terms: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", text or ""):
        if len(run) >= 3:
            terms.update(run[i:i + 3] for i in range(len(run) - 2))
    terms.update(word.lower() for word in re.findall(r"[a-zA-Z0-9]{3,}", text or ""))
    if not terms:
        return None
    return " OR ".join(f'"{term}"' for term in sorted(terms)[:12])


class MemoryStore:
    def __init__(self, db: Database, settings=None):
        self.db = db
        self.settings = settings

    @staticmethod
    def retention(row, at_ms: int | None = None, active_day: int | None = None) -> float:
        """艾宾浩斯保留率；有活跃天计数时只按“用户活跃的天”衰减。"""
        at = now_ms() if at_ms is None else at_ms
        created = int(_row_value(row, "created_at_ms", at))
        last = int(_row_value(row, "last_access_ms", created) or created)
        stability = float(_row_value(row, "stability_days", 1.0) or 1.0)
        row_day = _row_value(row, "last_access_day", None)
        if active_day and row_day is not None:
            elapsed_days = max(0, int(active_day) - int(row_day))
        else:
            elapsed_days = max(0.0, (at - last) / DAY_MS)
        return math.exp(-elapsed_days / max(stability, 0.05))

    async def current_active_day(self, account_id: str) -> int:
        row = await self.db.fetchone(
            "SELECT v FROM kv WHERE k=?", (f"active_day:{account_id}",)
        )
        if not row:
            return 0
        try:
            return int(json.loads(row["v"]).get("index", 0))
        except (ValueError, TypeError, json.JSONDecodeError):
            return 0

    async def touch_active_day(self, account_id: str, day: str) -> int:
        """每个自然日第一次对话时活跃天 +1；休假不制造遗忘。"""
        key = f"active_day:{account_id}"
        row = await self.db.fetchone("SELECT v FROM kv WHERE k=?", (key,))
        index = 0
        if row:
            try:
                data = json.loads(row["v"])
                index = int(data.get("index", 0))
                if data.get("date") == day:
                    return index
            except (ValueError, TypeError, json.JSONDecodeError):
                index = 0
        index += 1
        await self.db.execute(
            "INSERT INTO kv(k,v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (key, json.dumps({"date": day, "index": index})),
        )
        return index

    async def add(self, account_id: str, content: str, kind: str = "fact",
                  source_ids: list[str] | None = None,
                  commitment_id: str | None = None,
                  layer: str | None = None,
                  importance: float | None = None,
                  stability_days: float | None = None,
                  confidence: float | None = None) -> str:
        """写入记忆；长期事实先做冲突校验，再决定新增/合并/取代。"""
        layer = "short" if layer == "short" else "long"
        kind = kind or "fact"
        if importance is None:
            importance = 0.95 if kind == "profile" else 0.6 if kind == "preference" else 0.5
        importance = min(1.0, max(0.0, float(importance)))
        if confidence is None:
            confidence = 0.95 if kind in ("profile", "commitment") else 0.7
        confidence = min(1.0, max(0.0, float(confidence)))
        if stability_days is None:
            if kind == "profile":
                stability_days = LONG_STABILITY_BY_KIND["profile"]
            elif layer == "short":
                stability_days = SHORT_STABILITY_BASE + SHORT_STABILITY_SPAN * importance
            else:
                base = LONG_STABILITY_BY_KIND.get(kind, LONG_STABILITY_BY_KIND["fact"])
                stability_days = base * (0.6 + 0.8 * importance)
        embedding = None
        if self.settings is not None:
            embedding = pack(await embed_text(self.settings, content, db=self.db, account_id=account_id))
        created = now_ms()
        active_day = await self.current_active_day(account_id) if self.settings is not None else 0
        sources = source_ids or []
        evidence = max(1, len(sources))

        if (layer == "long" and kind in ("fact", "preference")
                and self.settings is not None
                and getattr(self.settings, "llm_base_url", None)
                and getattr(self.settings, "llm_memory_reconcile", True)):
            candidates = await self._reconcile_candidates(account_id, content, embedding)
            if candidates:
                relation, target_id, relation_confidence = await self._llm_reconcile(
                    account_id, content, kind, candidates
                )
                if relation == "duplicate" and target_id:
                    await self.db.execute(
                        "UPDATE memories SET evidence_count=evidence_count+1,"
                        " access_count=access_count+1, last_access_ms=?,"
                        " stability_days=min(stability_days*1.1, ?)"
                        " WHERE id=? AND deleted_at_ms IS NULL",
                        (created, MAX_STABILITY_DAYS, target_id),
                    )
                    await log(self.db, account_id, "system", "memory.duplicate", "memory", target_id)
                    return target_id
                if relation in ("update", "conflict") and target_id:
                    new_id = await self._insert_row(
                        account_id, content, kind, embedding, sources, commitment_id,
                        layer, importance, stability_days, confidence, evidence,
                        created, active_day,
                    )
                    await self.db.execute(
                        "UPDATE memories SET valid_to_ms=?, superseded_by=?"
                        " WHERE id=? AND account_id=? AND valid_to_ms IS NULL",
                        (created, new_id, target_id, account_id),
                    )
                    await log(self.db, account_id, "system", "memory.supersede", "memory", target_id)
                    return new_id

        return await self._insert_row(
            account_id, content, kind, embedding, sources, commitment_id,
            layer, importance, stability_days, confidence, evidence,
            created, active_day,
        )

    async def _insert_row(self, account_id: str, content: str, kind: str, embedding,
                          sources: list[str], commitment_id: str | None, layer: str,
                          importance: float, stability_days: float, confidence: float,
                          evidence: int, created: int, active_day: int,
                          merge_count: int = 0) -> str:
        memory_id = ulid()
        await self.db.execute(
            "INSERT INTO memories(id, account_id, kind, content, source_ids_json, commitment_id,"
            " embedding, layer, importance, stability_days, last_access_ms, access_count,"
            " created_at_ms, valid_from_ms, valid_to_ms, superseded_by, confidence,"
            " evidence_count, merge_count, dormant_at_ms, last_access_day)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (memory_id, account_id, kind, content[:2000], json.dumps(sources), commitment_id,
             embedding, layer, importance, float(stability_days), created, 0, created,
             created, None, None, confidence, evidence, merge_count, None, active_day),
        )
        await self.db.execute(
            "INSERT INTO memories_fts(memory_id, content) VALUES (?,?)",
            (memory_id, content[:2000]),
        )
        if embedding:
            await self._link_memory(account_id, memory_id, embedding, created)
        return memory_id

    async def _link_memory(self, account_id: str, memory_id: str, embedding: bytes,
                           at: int) -> int:
        rows = await self.db.fetchall(
            "SELECT id, embedding FROM memories WHERE account_id=? AND id<>?"
            " AND deleted_at_ms IS NULL AND valid_to_ms IS NULL AND embedding IS NOT NULL"
            " ORDER BY created_at_ms DESC LIMIT 200",
            (account_id, memory_id),
        )
        vector = unpack(embedding)
        scored = []
        for row in rows:
            similarity = cosine(vector, unpack(row["embedding"]))
            if similarity >= LINK_SIMILARITY:
                scored.append((similarity, row["id"]))
        scored.sort(reverse=True)
        linked = 0
        for similarity, other_id in scored[:LINK_LIMIT]:
            await self.db.execute(
                "INSERT OR REPLACE INTO memory_links(src_id, dst_id, weight, created_at_ms)"
                " VALUES (?,?,?,?)",
                (memory_id, other_id, float(similarity), at),
            )
            linked += 1
        return linked

    async def _reconcile_candidates(self, account_id: str, content: str,
                                    embedding: bytes | None) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT id, content, embedding FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL AND valid_to_ms IS NULL"
            " AND layer='long' AND kind IN ('fact','preference')"
            " ORDER BY created_at_ms DESC LIMIT 200",
            (account_id,),
        )
        vector = unpack(embedding) if embedding else []
        scored = []
        for row in rows:
            similarity = cosine(vector, unpack(row["embedding"])) if row["embedding"] and vector else 0.0
            lexical = _lexical_overlap(content, row["content"])
            rank = max(similarity, lexical)
            if rank >= RECONCILE_SIMILARITY:
                scored.append((rank, row))
        scored.sort(key=lambda item: -item[0])
        return [row for _, row in scored[:5]]

    async def _llm_reconcile(self, account_id: str, content: str, kind: str,
                             candidates: list[dict]) -> tuple[str, str | None, float]:
        lines = [f"{index}. {row['content']}" for index, row in enumerate(candidates)]
        await log(self.db, account_id, "system", "llm.egress", "memory_reconcile")
        try:
            headers = {"Authorization": f"Bearer {self.settings.llm_api_key or 'none'}"}
            async with async_client(20) as client:
                response = await post_json_with_retry(
                    client,
                    f"{self.settings.llm_base_url.rstrip('/')}/chat/completions",
                    headers=headers,
                    json_body={
                        "model": self.settings.llm_model,
                        "messages": [
                            {"role": "system", "content": RECONCILE_PROMPT},
                            {"role": "user", "content": f"类型：{kind}\n新事实：{content}\n已有记忆：\n"
                                                        + "\n".join(lines)},
                        ],
                        "temperature": 0.1,
                    },
                )
                raw = response.json()["choices"][0]["message"]["content"]
            relation, target, confidence = parse_reconcile(raw)
            target_id = candidates[target]["id"] if target is not None and 0 <= target < len(candidates) else None
            return relation, target_id, confidence
        except Exception:
            return "independent", None, 0.0

    async def _llm_summarize_cluster(self, account_id: str,
                                     cluster: list) -> dict | None:
        try:
            lines = [f"- {row['content']}" for row in cluster]
            await log(self.db, account_id, "system", "llm.egress", "memory_consolidate")
            headers = {"Authorization": f"Bearer {self.settings.llm_api_key or 'none'}"}
            async with async_client(25) as client:
                response = await post_json_with_retry(
                    client,
                    f"{self.settings.llm_base_url.rstrip('/')}/chat/completions",
                    headers=headers,
                    json_body={
                        "model": self.settings.llm_model,
                        "messages": [
                            {"role": "system", "content": CLUSTER_SUMMARY_PROMPT},
                            {"role": "user", "content": "\n".join(lines)},
                        ],
                        "temperature": 0.2,
                    },
                )
                raw = response.json()["choices"][0]["message"]["content"]
            return parse_cluster_summary(raw)
        except Exception as exc:
            logger.warning("memory cluster summarize failed: %s", exc)
            return None

    async def _llm_consolidate(self, account_id: str, short_rows: list,
                               at: int, active_day: int) -> set[str]:
        """睡眠巩固：把 3 条以上相关的短期记忆压成 1 条长期记忆。"""
        if not (self.settings and getattr(self.settings, "llm_base_url", None)
                and getattr(self.settings, "llm_memory_summarize", True)):
            return set()
        used: set[str] = set()
        consumed: set[str] = set()
        clusters: list[list] = []
        for index, row in enumerate(short_rows):
            if row["id"] in used or not row["embedding"]:
                continue
            group = [row]
            used.add(row["id"])
            for other in short_rows[index + 1:]:
                if other["id"] in used or other["kind"] != row["kind"] or not other["embedding"]:
                    continue
                if cosine(unpack(row["embedding"]), unpack(other["embedding"])) >= CLUSTER_SIMILARITY:
                    group.append(other)
                    used.add(other["id"])
            if len(group) >= CLUSTER_MIN_SIZE:
                clusters.append(group)
            if len(clusters) >= CLUSTER_MAX_PER_RUN:
                break
        for cluster in clusters:
            summary = await self._llm_summarize_cluster(account_id, cluster)
            if not summary:
                continue
            sources: list[str] = []
            evidence = 0
            confidence = 0.0
            importance = 0.0
            for row in cluster:
                try:
                    sources.extend(json.loads(row["source_ids_json"] or "[]"))
                except (TypeError, json.JSONDecodeError):
                    pass
                evidence += int(row["evidence_count"] or 1)
                confidence = max(confidence, float(row["confidence"] or 0.7))
                importance = max(importance, float(row["importance"] or 0.5))
            base = LONG_STABILITY_BY_KIND.get(summary["kind"], LONG_STABILITY_BY_KIND["fact"])
            stability = base * (0.6 + 0.8 * max(importance, summary["importance"]))
            embedding = pack(
                await embed_text(self.settings, summary["content"], db=self.db, account_id=account_id)
            )
            new_id = await self._insert_row(
                account_id, summary["content"], summary["kind"], embedding, sources, None,
                "long", max(importance, summary["importance"]), stability,
                max(confidence, summary["confidence"]), evidence, at, active_day,
                merge_count=len(cluster),
            )
            for row in cluster:
                await self.db.execute(
                    "UPDATE memories SET valid_to_ms=?, superseded_by=? WHERE id=?",
                    (at, new_id, row["id"]),
                )
                await log(self.db, account_id, "system", "memory.consolidate", "memory", new_id)
                consumed.add(row["id"])
        return consumed

    def _view(self, row, at_ms: int | None = None,
              active_day: int | None = None) -> dict:
        item = dict(row)
        item["retention"] = round(self.retention(row, at_ms, active_day), 4)
        return item

    async def list(self, account_id: str, limit: int = 50) -> list[dict]:
        rows = await self.db.fetchall(
            "SELECT id, kind, content, layer, importance, stability_days, last_access_ms,"
            " access_count, created_at_ms, confidence, evidence_count, merge_count,"
            " last_access_day FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL AND valid_to_ms IS NULL"
            " AND dormant_at_ms IS NULL ORDER BY created_at_ms DESC LIMIT ?",
            (account_id, limit),
        )
        at = now_ms()
        active_day = await self.current_active_day(account_id)
        return [self._view(row, at, active_day) for row in rows]

    async def backfill_embeddings(self, limit: int = 50) -> int:
        """为历史记忆补向量；只处理缺失项，避免每次启动重复计算。"""
        if self.settings is None:
            return 0
        rows = await self.db.fetchall(
            "SELECT id, account_id, content FROM memories WHERE embedding IS NULL AND deleted_at_ms IS NULL"
            " ORDER BY created_at_ms DESC LIMIT ?",
            (limit,),
        )
        for row in rows:
            vector = await embed_text(self.settings, row["content"], db=self.db, account_id=row["account_id"])
            await self.db.execute(
                "UPDATE memories SET embedding=? WHERE id=?", (pack(vector), row["id"])
            )
        return len(rows)

    async def ensure_indexes(self) -> None:
        """补齐 FTS、有效期字段与历史记忆关联，兼容直接写库的画像/导入工具。"""
        try:
            await self.db.execute(
                "INSERT INTO memories_fts(memory_id, content)"
                " SELECT id, content FROM memories"
                " WHERE deleted_at_ms IS NULL AND id NOT IN (SELECT memory_id FROM memories_fts)"
            )
        except Exception:
            pass
        await self.db.execute(
            "UPDATE memories SET valid_from_ms=created_at_ms WHERE valid_from_ms IS NULL"
        )
        await self.backfill_links()

    async def backfill_links(self, limit: int = 300) -> int:
        """为历史记忆补关联边；严格按 account_id 隔离，避免跨账户连边。"""
        rows = await self.db.fetchall(
            "SELECT id, account_id, embedding FROM memories WHERE deleted_at_ms IS NULL"
            " AND valid_to_ms IS NULL AND embedding IS NOT NULL"
            " ORDER BY created_at_ms DESC LIMIT ?",
            (limit,),
        )
        if len(rows) < 2:
            return 0
        linked = {row["src_id"] for row in await self.db.fetchall("SELECT src_id FROM memory_links")}
        by_account: dict[str, list] = {}
        for row in rows:
            by_account.setdefault(row["account_id"], []).append(row)
        created = 0
        at = now_ms()
        for account_rows in by_account.values():
            if len(account_rows) < 2:
                continue
            vectors = {row["id"]: unpack(row["embedding"]) for row in account_rows}
            for row in account_rows:
                if row["id"] in linked:
                    continue
                scored = []
                for other_id, vector in vectors.items():
                    if other_id == row["id"]:
                        continue
                    similarity = cosine(vectors[row["id"]], vector)
                    if similarity >= LINK_SIMILARITY:
                        scored.append((similarity, other_id))
                scored.sort(reverse=True)
                for similarity, other_id in scored[:LINK_LIMIT]:
                    await self.db.execute(
                        "INSERT OR IGNORE INTO memory_links(src_id, dst_id, weight, created_at_ms)"
                        " VALUES (?,?,?,?)",
                        (row["id"], other_id, float(similarity), at),
                    )
                    created += 1
        return created

    async def _keyword_ids(self, account_id: str, query: str) -> set[str]:
        ids: set[str] = set()
        fts_query = _fts_query(query)
        if fts_query:
            try:
                rows = await self.db.fetchall(
                    "SELECT f.memory_id FROM memories_fts f"
                    " JOIN memories m ON m.id=f.memory_id"
                    " WHERE memories_fts MATCH ? AND m.account_id=?"
                    " AND m.deleted_at_ms IS NULL AND m.valid_to_ms IS NULL LIMIT 80",
                    (fts_query, account_id),
                )
                ids.update(row["memory_id"] for row in rows)
            except Exception:
                pass
        if len(query) >= 2:
            rows = await self.db.fetchall(
                "SELECT id FROM memories WHERE account_id=? AND deleted_at_ms IS NULL"
                " AND valid_to_ms IS NULL AND content LIKE ? LIMIT 80",
                (account_id, f"%{query}%"),
            )
            ids.update(row["id"] for row in rows)
        return ids

    @staticmethod
    def _final_score(base: float, retention: float, importance: float,
                     confidence: float, evidence: int, dormant: bool) -> float:
        score = base * (0.35 + 0.65 * retention)
        score *= 0.75 + 0.5 * importance
        score *= 0.85 + 0.15 * confidence
        score *= 1 + min(5, evidence) * 0.02
        if dormant:
            score *= 0.55
        return score

    @staticmethod
    def _similarity(query_vector: list[float], local_query_vector: list[float],
                    blob: bytes | None) -> float:
        if not blob:
            return 0.0
        stored = unpack(blob)
        if len(stored) == len(query_vector):
            return cosine(query_vector, stored)
        if len(stored) == LOCAL_DIM:
            return cosine(local_query_vector, stored)
        return 0.0

    async def search(self, account_id: str, query: str, limit: int = 12) -> list[dict]:
        """混合检索：向量 + 关键词 + 保留率 + 重要性 + 置信度 + 1 跳关联。"""
        query = (query or "").strip()
        if not query or self.settings is None:
            return await self.list(account_id, limit)
        rows = await self.db.fetchall(
            "SELECT " + MEMORY_FIELDS + " FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL AND valid_to_ms IS NULL"
            " ORDER BY created_at_ms DESC LIMIT 500",
            (account_id,),
        )
        query_vector = await embed_text(self.settings, query, db=self.db, account_id=account_id)
        local_query_vector = (
            query_vector if len(query_vector) == LOCAL_DIM else local_embed(query)
        )
        keyword_ids = await self._keyword_ids(account_id, query)
        at = now_ms()
        active_day = await self.current_active_day(account_id)
        scored = []
        for row in rows:
            retention = self.retention(row, at, active_day)
            if row["layer"] == "short" and retention <= FORGET_RETENTION:
                continue
            similarity = self._similarity(query_vector, local_query_vector, row["embedding"])
            lexical = _lexical_overlap(query, row["content"])
            keyword = 0.85 if row["id"] in keyword_ids else 0.0
            base = 0.7 * similarity + 0.3 * max(lexical, keyword)
            if base <= 0:
                continue
            score = self._final_score(
                base, retention, float(row["importance"] or 0.5),
                float(row["confidence"] or 0.7), int(row["evidence_count"] or 1),
                row["dormant_at_ms"] is not None,
            )
            scored.append((score, retention, row))
        if not scored:
            return await self.list(account_id, limit)
        scored.sort(key=lambda item: (-item[0], -item[2]["created_at_ms"]))
        selected = scored[:limit]
        expanded = await self._expand_links(
            account_id, selected, query_vector, query, at, active_day
        )
        combined = selected + expanded
        await self.reinforce([row["id"] for _, _, row in combined], at, active_day)
        return [
            {
                "id": row["id"],
                "kind": row["kind"],
                "content": row["content"],
                "layer": row["layer"],
                "importance": round(float(row["importance"] or 0.5), 2),
                "confidence": round(float(row["confidence"] or 0.7), 2),
                "evidence_count": int(row["evidence_count"] or 1),
                "retention": round(retention, 4),
                "created_at_ms": row["created_at_ms"],
                "score": round(score, 4),
            }
            for score, retention, row in combined
        ]

    async def _expand_links(self, account_id: str, selected: list, query_vector: list,
                            query: str, at: int, active_day: int) -> list:
        parent_ids = [row["id"] for _, _, row in selected[:5]]
        if not parent_ids:
            return []
        parent_scores = {row["id"]: score for score, _, row in selected}
        placeholders = ",".join("?" for _ in parent_ids)
        links = await self.db.fetchall(
            f"SELECT src_id, dst_id, weight FROM memory_links"
            f" WHERE src_id IN ({placeholders}) OR dst_id IN ({placeholders}) LIMIT 50",
            tuple(parent_ids) + tuple(parent_ids),
        )
        candidate_scores: dict[str, float] = {}
        for link in links:
            parent = link["src_id"] if link["src_id"] in parent_scores else link["dst_id"]
            other = link["dst_id"] if parent == link["src_id"] else link["src_id"]
            if other in parent_scores:
                continue
            bonus = parent_scores.get(parent, 0.0) * float(link["weight"]) * 0.45
            candidate_scores[other] = max(candidate_scores.get(other, 0.0), bonus)
        if not candidate_scores:
            return []
        ids = list(candidate_scores)[:12]
        placeholders = ",".join("?" for _ in ids)
        rows = await self.db.fetchall(
            "SELECT " + MEMORY_FIELDS + f" FROM memories WHERE id IN ({placeholders})"
            " AND account_id=? AND deleted_at_ms IS NULL AND valid_to_ms IS NULL",
            tuple(ids) + (account_id,),
        )
        local_query_vector = (
            query_vector if len(query_vector) == LOCAL_DIM else local_embed(query)
        )
        expanded = []
        for row in rows:
            retention = self.retention(row, at, active_day)
            if row["layer"] == "short" and retention <= FORGET_RETENTION:
                continue
            similarity = self._similarity(query_vector, local_query_vector, row["embedding"])
            lexical = _lexical_overlap(query, row["content"])
            base = 0.7 * similarity + 0.3 * lexical
            score = self._final_score(
                base, retention, float(row["importance"] or 0.5),
                float(row["confidence"] or 0.7), int(row["evidence_count"] or 1),
                row["dormant_at_ms"] is not None,
            ) + candidate_scores.get(row["id"], 0.0)
            expanded.append((score, retention, row))
        expanded.sort(key=lambda item: -item[0])
        return expanded[:4]

    async def reinforce(self, memory_ids: list[str], at_ms: int | None = None,
                        active_day: int | None = None) -> int:
        """使用强化：被检索到即延长稳定度；休眠记忆被唤醒。"""
        at = now_ms() if at_ms is None else at_ms
        count = 0
        for memory_id in memory_ids:
            row = await self.db.fetchone(
                "SELECT account_id, stability_days, dormant_at_ms FROM memories"
                " WHERE id=? AND deleted_at_ms IS NULL",
                (memory_id,),
            )
            if not row:
                continue
            stability = min(MAX_STABILITY_DAYS, float(row["stability_days"] or 1.0) * 1.4 + 0.25)
            await self.db.execute(
                "UPDATE memories SET last_access_ms=?, last_access_day=COALESCE(?, last_access_day),"
                " access_count=access_count+1, stability_days=?, dormant_at_ms=NULL WHERE id=?",
                (at, active_day, stability, memory_id),
            )
            if row["dormant_at_ms"] is not None:
                await log(self.db, row["account_id"], "system", "memory.revive", "memory", memory_id)
            count += 1
        return count

    @staticmethod
    def _stronger(a, b):
        """重复记忆保留更重要、更常被用到、更早建立的一条。"""
        def rank(row):
            return (
                float(row["importance"] or 0),
                int(row["access_count"] or 0),
                -int(row["created_at_ms"]),
            )

        return (a, b) if rank(a) >= rank(b) else (b, a)

    async def consolidate(self, account_id: str, at_ms: int | None = None) -> dict:
        """睡眠巩固：LLM 语义合并 → 重复合并 → 晋升 → 遗忘 → 长期休眠。"""
        at = now_ms() if at_ms is None else at_ms
        active_day = await self.current_active_day(account_id)
        rows = await self.db.fetchall(
            "SELECT id, kind, content, importance, stability_days, last_access_ms, access_count,"
            " created_at_ms, layer, embedding, source_ids_json, confidence, evidence_count,"
            " dormant_at_ms, last_access_day FROM memories"
            " WHERE account_id=? AND deleted_at_ms IS NULL AND valid_to_ms IS NULL",
            (account_id,),
        )
        short_rows = [row for row in rows if row["layer"] == "short"]
        consumed = await self._llm_consolidate(account_id, short_rows, at, active_day)
        merged: set[str] = set(consumed)
        merged_count = 0
        for index, row in enumerate(short_rows):
            if row["id"] in merged or not row["embedding"]:
                continue
            for other in short_rows[index + 1:]:
                if other["id"] in merged or other["kind"] != row["kind"] or not other["embedding"]:
                    continue
                if cosine(unpack(row["embedding"]), unpack(other["embedding"])) < MERGE_SIMILARITY:
                    continue
                keep, drop = self._stronger(row, other)
                await self.db.execute("UPDATE memories SET deleted_at_ms=? WHERE id=?", (at, drop["id"]))
                await self.db.execute(
                    "UPDATE memories SET merge_count=merge_count+1,"
                    " evidence_count=evidence_count+?, importance=max(importance, ?) WHERE id=?",
                    (int(drop["evidence_count"] or 1), float(drop["importance"] or 0.5), keep["id"]),
                )
                await log(self.db, account_id, "system", "memory.merge", "memory", keep["id"])
                merged.add(drop["id"])
                merged_count += 1
                if drop["id"] == row["id"]:
                    break

        promoted = forgotten = dormant = 0
        for row in short_rows:
            if row["id"] in merged:
                continue
            importance = float(row["importance"] or 0.5)
            retention = self.retention(row, at, active_day)
            access_count = int(row["access_count"] or 0)
            old_enough = at - int(row["created_at_ms"]) >= PROMOTION_MIN_AGE_MS
            if (
                (importance >= 0.8 and old_enough)
                or (access_count >= 2 and importance >= 0.5)
                or (access_count >= 1 and retention <= 0.3)
            ):
                stability = max(
                    float(row["stability_days"] or 0),
                    PROMOTION_STABILITY_BASE + PROMOTION_STABILITY_SPAN * importance,
                )
                await self.db.execute(
                    "UPDATE memories SET layer='long', stability_days=?, last_access_ms=?,"
                    " last_access_day=?, promoted_at_ms=? WHERE id=?",
                    (stability, at, active_day, at, row["id"]),
                )
                await log(self.db, account_id, "system", "memory.promote", "memory", row["id"])
                promoted += 1
                continue
            if retention <= FORGET_RETENTION:
                await self.db.execute("UPDATE memories SET deleted_at_ms=? WHERE id=?", (at, row["id"]))
                await log(self.db, account_id, "system", "memory.forget", "memory", row["id"])
                forgotten += 1

        for row in rows:
            if row["layer"] != "long" or row["dormant_at_ms"] is not None:
                continue
            if self.retention(row, at, active_day) <= DORMANT_RETENTION:
                await self.db.execute(
                    "UPDATE memories SET dormant_at_ms=? WHERE id=?", (at, row["id"])
                )
                await log(self.db, account_id, "system", "memory.dormant", "memory", row["id"])
                dormant += 1
        return {
            "promoted": promoted,
            "merged": merged_count,
            "forgotten": forgotten,
            "summarized": len(consumed),
            "dormant": dormant,
        }

    async def consolidate_all(self, at_ms: int | None = None) -> dict:
        rows = await self.db.fetchall("SELECT id FROM accounts WHERE status='active'")
        return {row["id"]: await self.consolidate(row["id"], at_ms) for row in rows}

    async def forget_faded(self, at_ms: int | None = None) -> int:
        """后台遗忘：短期记忆保留率过低即软删除；长期记忆只休眠。"""
        at = now_ms() if at_ms is None else at_ms
        rows = await self.db.fetchall(
            "SELECT id, account_id, stability_days, last_access_ms, created_at_ms,"
            " last_access_day FROM memories"
            " WHERE deleted_at_ms IS NULL AND layer='short'"
        )
        forgotten = 0
        for row in rows:
            active_day = await self.current_active_day(row["account_id"])
            if self.retention(row, at, active_day) > FORGET_RETENTION:
                continue
            await self.db.execute("UPDATE memories SET deleted_at_ms=? WHERE id=?", (at, row["id"]))
            await log(self.db, row["account_id"], "system", "memory.forget", "memory", row["id"])
            forgotten += 1
        return forgotten

    async def delete(self, account_id: str, memory_id: str) -> bool:
        row = await self.db.fetchone("SELECT id FROM memories WHERE id=? AND account_id=?", (memory_id, account_id))
        if not row:
            return False
        await self.db.execute(
            "UPDATE memories SET deleted_at_ms=? WHERE id=?", (now_ms(), memory_id)
        )
        await log(self.db, account_id, "user", "memory.delete", "memory", memory_id)
        return True

    async def purge(self, before_ms: int | None = None) -> int:
        """tombstone 之后的后台物理删除；同步清理 FTS。"""
        cutoff = before_ms or (now_ms() - 24 * 3600 * 1000)
        rows = await self.db.fetchall(
            "SELECT id FROM memories WHERE deleted_at_ms IS NOT NULL AND deleted_at_ms<=?",
            (cutoff,),
        )
        for row in rows:
            await self.db.execute("DELETE FROM memories_fts WHERE memory_id=?", (row["id"],))
            await self.db.execute(
                "DELETE FROM memory_links WHERE src_id=? OR dst_id=?", (row["id"], row["id"])
            )
        return await self.db.execute(
            "DELETE FROM memories WHERE deleted_at_ms IS NOT NULL AND deleted_at_ms<=?", (cutoff,)
        )

    async def soft_delete_account(self, account_id: str) -> None:
        await self.db.execute(
            "UPDATE accounts SET status='deleting', deleted_at_ms=? WHERE id=?", (now_ms(), account_id)
        )
        await log(self.db, account_id, "user", "account.delete", "account", account_id)

    async def purge_expired_accounts(self, now: int | None = None) -> int:
        now = now or now_ms()
        rows = await self.db.fetchall(
            "SELECT id FROM accounts WHERE status='deleting' AND deleted_at_ms IS NOT NULL AND deleted_at_ms<=?",
            (now - 30 * 86400 * 1000,),
        )
        count = 0
        for row in rows:
            account_id = row["id"]
            await self.db.execute(
                "DELETE FROM memories_fts WHERE memory_id IN"
                " (SELECT id FROM memories WHERE account_id=?)",
                (account_id,),
            )
            await self.db.execute(
                "DELETE FROM memory_links WHERE src_id IN (SELECT id FROM memories WHERE account_id=?)"
                " OR dst_id IN (SELECT id FROM memories WHERE account_id=?)",
                (account_id, account_id),
            )
            await self.db.execute(
                "DELETE FROM capabilities WHERE device_id IN"
                " (SELECT id FROM devices WHERE account_id=?)",
                (account_id,),
            )
            for table in (
                "events", "states", "situations", "policies", "intents", "feedback", "memories",
                "commitments", "messages", "conversation_summaries", "conversations",
                "signal_weights", "signal_candidates", "signal_weights_history",
                "trait_profiles", "preference_seeds", "budget_ledger",
                "presence", "devices", "device_credentials", "event_payload_cache",
                "event_catalog", "dedupe", "policy_decisions", "evaluation_runs",
                "evaluation_consumed", "evaluation_state", "pairing_sessions", "user_sessions",
                "feature_stats", "audit_log",
            ):
                column = "account_id"
                await self.db.execute(f"DELETE FROM {table} WHERE {column}=?", (account_id,))
            for key in (
                f"eval_gate:{account_id}",
                f"eval_last_ms:{account_id}",
                f"discovery_last:{account_id}",
                f"eval_cursor:{account_id}",
                f"active_day:{account_id}",
                f"drift_far:{account_id}",
            ):
                await self.db.execute("DELETE FROM kv WHERE k=?", (key,))
            await self.db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            count += 1
        return count
