import os
import re
import gc
import sys
import json
import math
import time
import random
import shutil
import hashlib
import platform
import importlib.util
import unicodedata
from pathlib import Path
from collections import defaultdict, deque

import numpy as np
import pandas as pd

HF_REPO = "anacodicai-labs/covidqa-bench"
HERE = Path(__file__).resolve().parent
KS = [1, 3, 5, 10, 20, 50, 100]
TOPK = 100
PRIMARY = "ndcg@10"
HARD_TYPES = ["lexical_gap", "multi_hop", "no_anchor", "reasoning"]
SPLITS = ["original"] + HARD_TYPES
SETTINGS = ["questions_only", "full_with_decoys"]

CONTEXT_RE = re.compile("|".join([
    r"\bthis (study|report|review|paper|article|research|analysis|trial|survey|work|letter|editorial|commentary|case|investigation|experiment|project|protocol|manuscript|publication|passage|text|document)\b",
    r"\b(the|our) (present|current) (study|work|analysis)\b",
    r"\bthe (authors|researchers|investigators|passage|text|document)\b",
    r"\bthese (authors|researchers|investigators|studies|results|findings)\b",
    r"\b(in|from|of) (this|the) (study|paper|report|review|article|passage)\b",
    r"^(is there|are there) (a |any )?(treatment|vaccine|cure|therapy)s?\??$",
    r"^what (did|do) (they|the authors) ",
    r"\bpassage\s?[ab]\b",
    r"\baccording to (the )?passage",
]), re.IGNORECASE)


def env(name, default=None):
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def env_bool(name, default=False):
    v = os.environ.get(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "y", "on")


def in_colab():
    try:
        return importlib.util.find_spec("google.colab") is not None and os.path.exists("/var/colab/hostname")
    except ModuleNotFoundError:
        return False


def in_kaggle():
    return bool(os.environ.get("KAGGLE_KERNEL_RUN_TYPE")) or os.path.isdir("/kaggle/working")


def load_profile(name=None):
    profiles = json.loads((HERE / "profiles.json").read_text(encoding="utf-8"))
    name = name or env("BENCH_PROFILE") or ("colab" if in_colab() else "kaggle" if in_kaggle() else "laptop")
    if name not in profiles:
        raise ValueError(f"unknown profile '{name}', choose one of {list(profiles)}")
    p = dict(profiles[name])
    p["name"] = name
    return p


def load_catalog():
    return json.loads((HERE / "embedders.json").read_text(encoding="utf-8"))


def resolve_cfg(e):
    c = dict(e)
    for field in ("model", "base_url"):
        if c.get(f"{field}_env"):
            c[field] = env(c[f"{field}_env"], c.get(field))
    return c


def results_dir(profile):
    d = HERE / "results" / profile["name"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def cache_dir(profile):
    raw = env("BENCH_CACHE_DIR", profile.get("cache_dir", "cache"))
    d = Path(raw) if os.path.isabs(raw) else HERE / raw
    d.mkdir(parents=True, exist_ok=True)
    return d


def set_seed(seed):
    random.seed(seed)
    np.random.seed(seed)
    try:
        import torch
        torch.manual_seed(seed)
    except ImportError:
        pass


def pick_device(choice="auto"):
    try:
        import torch
    except ImportError:
        return "cpu"
    if choice == "cpu":
        return "cpu"
    if choice == "cuda":
        assert torch.cuda.is_available(), "cuda selected but not available"
        return "cuda"
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def hardware_info(device):
    hw = {"device": device, "python": sys.version.split()[0], "platform": platform.platform(), "colab": in_colab(), "kaggle": in_kaggle()}
    try:
        import torch
        hw["torch"] = torch.__version__
        if device == "cuda":
            cap = torch.cuda.get_device_capability(0)
            hw.update({"gpu": torch.cuda.get_device_name(0), "arch": f"sm_{cap[0]}{cap[1]}",
                       "vram_gb": round(torch.cuda.get_device_properties(0).total_memory / 2**30, 1)})
    except ImportError:
        hw["torch"] = None
    for lib in ("transformers", "sentence_transformers", "faiss", "bm25s", "pylate", "plotly"):
        try:
            mod = __import__(lib)
            hw[lib] = getattr(mod, "__version__", "installed")
        except Exception:
            hw[lib] = None
    try:
        import psutil
        hw["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except ImportError:
        pass
    return hw


def vram_gb():
    try:
        import torch
        if torch.cuda.is_available():
            return torch.cuda.get_device_properties(0).total_memory / 2**30
    except ImportError:
        pass
    return 0.0


def free_memory():
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def append_jsonl(path, row):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()[:16]


def resolve_file(local, remote):
    if local:
        return Path(local)
    from huggingface_hub import hf_hub_download
    return Path(hf_hub_download(HF_REPO, remote, repo_type="dataset"))


def norm(s):
    s = unicodedata.normalize("NFKC", str(s)).lower()
    s = re.sub(r"(\w)-\s+(\w)", r"\1\2", s)
    return re.sub(r"\s+", " ", s).strip()


def paper_of(chunk_id):
    return str(chunk_id).split(":")[0]


def heading_of(c):
    sp = c.get("section_path")
    if isinstance(sp, list):
        return " / ".join(str(x) for x in sp if x)
    return str(sp or "")


_STEMMER = None
_STOP = None


def _text_tools():
    global _STEMMER, _STOP
    if _STEMMER is None:
        import Stemmer
        from bm25s.stopwords import STOPWORDS_EN
        _STEMMER = Stemmer.Stemmer("english")
        _STOP = set(STOPWORDS_EN) | {"study", "studies", "patient", "patients", "found", "use", "used", "using", "also", "may", "one", "two"}
    return _STEMMER, _STOP


def content_words(text):
    _, stop = _text_tools()
    return [t for t in re.findall(r"[a-z0-9]+", norm(text)) if t not in stop and len(t) > 2]


def content_stems(text):
    stemmer, _ = _text_tools()
    return set(stemmer.stemWords(content_words(text)))


def lexical_overlap(question, passage_stems):
    q = content_stems(question)
    if not q:
        return 1.0
    return len(q & passage_stems) / len(q)


def token_jaccard(a, b):
    x, y = content_stems(a), content_stems(b)
    if not x or not y:
        return 0.0
    return len(x & y) / len(x | y)


class Corpus:
    def __init__(self, text_field="embed_text"):
        self.text_field = text_field
        self.q_path = resolve_file(env("COVIDQA_QUESTIONS"), "gold/questions.jsonl")
        self.c_path = resolve_file(env("COVIDQA_CHUNKS"), "chunks.jsonl")
        raw = read_jsonl(self.c_path)
        self.chunks = pd.DataFrame({
            "chunk_id": [str(c["chunk_id"]) for c in raw],
            "paper": [paper_of(c["chunk_id"]) for c in raw],
            "heading": [heading_of(c) for c in raw],
            "title": [str(c.get("title") or "") for c in raw],
            "text": [c.get("text") or "" for c in raw],
            "index_text": [c.get(text_field) or c.get("text") or "" for c in raw],
        })
        del raw
        assert self.chunks.chunk_id.is_unique
        self.questions_raw = read_jsonl(self.q_path)
        self.data_hash = {"questions": file_sha(self.q_path), "chunks": file_sha(self.c_path)}
        self.ids = self.chunks.chunk_id.to_numpy()
        self.id_set = set(self.ids)
        self.id_to_row = {c: i for i, c in enumerate(self.ids)}
        self.paper_rows = {p: np.asarray(ix) for p, ix in self.chunks.groupby("paper").indices.items()}
        self.norm_text = [norm(t) for t in self.chunks.text]
        qpapers = {q["paper_id"] for q in self.questions_raw}
        self.q_rows = np.where(self.chunks.paper.isin(qpapers))[0]
        self.setting_rows = {"questions_only": self.q_rows, "full_with_decoys": np.arange(len(self.chunks))}
        self._stems = {}

    @classmethod
    def from_frame(cls, chunks, data_hash, questions_raw=None, text_field="index_text"):
        self = cls.__new__(cls)
        self.text_field = text_field
        self.chunks = chunks.reset_index(drop=True)
        self.questions_raw = questions_raw or []
        self.data_hash = dict(data_hash)
        self.ids = self.chunks.chunk_id.to_numpy()
        self.id_set = set(self.ids)
        self.id_to_row = {c: i for i, c in enumerate(self.ids)}
        self.paper_rows = {p: np.asarray(ix) for p, ix in self.chunks.groupby("paper").indices.items()}
        self.norm_text = [norm(t) for t in self.chunks.text]
        self.q_rows = np.arange(len(self.chunks))
        self.setting_rows = {"questions_only": self.q_rows}
        self._stems = {}
        return self

    def __len__(self):
        return len(self.chunks)

    def stems(self, row):
        if row not in self._stems:
            self._stems[row] = content_stems(self.chunks.text.iat[row])
        return self._stems[row]

    def text_rel(self, papers, spans):
        out = []
        for span in spans:
            s = norm(span)
            if not s:
                continue
            for p in papers:
                for i in self.paper_rows.get(p, []):
                    if s in self.norm_text[i]:
                        out.append(self.ids[i])
        return sorted(set(out))

    def summary(self):
        return pd.DataFrame([{"setting": s, "chunks": len(r), "papers": self.chunks.paper.iloc[r].nunique()} for s, r in self.setting_rows.items()])


def original_questions(corpus):
    rows = []
    for q in corpus.questions_raw:
        gold = [g for g in (q.get("gold_chunk_ids") or []) if g in corpus.id_set]
        rows.append({
            "qid": str(q["id"]), "split": "original", "question": q["question"], "answer": q.get("gold_answer", ""),
            "papers": [q["paper_id"]], "gold_ids": gold, "answer_spans": [q.get("gold_answer", "")],
            "match": q.get("match"), "context_dependent": bool(CONTEXT_RE.search(q["question"].strip())),
            "source_ids": [str(q["id"])],
        })
    df = pd.DataFrame(rows)
    df["n_gold"] = df.gold_ids.map(len)
    return df


def find_hard_file(profile):
    candidates = [env("HARD_QUESTIONS"), HERE / "hard" / "hard_questions.jsonl", results_dir(profile) / "hard_questions.jsonl"]
    for other in ("colab", "kaggle", "laptop"):
        if other != profile["name"]:
            candidates.append(HERE / "results" / other / "hard_questions.jsonl")
    for c in candidates:
        if c and Path(c).exists():
            return Path(c)
    try:
        from huggingface_hub import hf_hub_download
        return Path(hf_hub_download(HF_REPO, "hard/hard_questions.jsonl", repo_type="dataset"))
    except Exception:
        return None


def hard_questions(corpus, path):
    if path is None:
        return pd.DataFrame(columns=["qid", "split", "question", "answer", "papers", "gold_ids", "answer_spans", "context_dependent", "source_ids", "n_gold"])
    rows = []
    for h in read_jsonl(path):
        gold = [g for g in h["gold_chunk_ids"] if g in corpus.id_set]
        rows.append({
            "qid": h["id"], "split": h["type"], "question": h["question"], "answer": h.get("gold_answer", ""),
            "papers": h.get("paper_ids") or [h.get("paper_id")], "gold_ids": gold, "answer_spans": h.get("answer_spans") or [h.get("gold_answer", "")],
            "match": "generated", "context_dependent": False, "source_ids": h.get("source_question_ids", []),
        })
    df = pd.DataFrame(rows)
    df["n_gold"] = df.gold_ids.map(len)
    return df


DISC = 1.0 / np.log2(np.arange(2, TOPK + 2))


def score_list(ranked_ids, relevant, ks=KS):
    rel = set(relevant)
    n_rel = len(rel)
    ranked = list(ranked_ids)[:TOPK]
    flags = np.fromiter((d in rel for d in ranked), dtype=float, count=len(ranked))
    hit_pos = np.flatnonzero(flags)
    first = int(hit_pos[0]) + 1 if hit_pos.size else None
    out = {}
    for k in ks:
        f = flags[:k]
        h = f.sum()
        out[f"hit@{k}"] = float(h > 0)
        out[f"recall@{k}"] = h / n_rel if n_rel else np.nan
        out[f"all@{k}"] = float(h >= n_rel) if n_rel else np.nan
        out[f"mrr@{k}"] = 1.0 / first if first is not None and first <= k else 0.0
        idcg = DISC[: min(k, n_rel)].sum()
        out[f"ndcg@{k}"] = float((f * DISC[: len(f)]).sum() / idcg) if idcg else np.nan
    out["first_rank"] = first if first is not None else np.nan
    return out


def metric_self_test():
    demo = score_list(["a", "x", "b", "y", "z"], {"a", "b"}, ks=[5])
    assert abs(demo["ndcg@5"] - (1 + 1 / np.log2(4)) / (1 + 1 / np.log2(3))) < 1e-9
    assert demo["all@5"] == 1.0 and demo["first_rank"] == 1
    demo = score_list(["x", "a"], {"a", "b"}, ks=[1, 2])
    assert demo["hit@1"] == 0.0 and demo["recall@2"] == 0.5 and demo["all@2"] == 0.0
    return True


def boot_ci(values, iters=2000, seed=42):
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    if v.size == 0:
        return np.nan, np.nan
    rs = np.random.RandomState(seed)
    means = v[rs.randint(0, v.size, size=(iters, v.size))].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def paired(a, b, iters=2000, seed=42):
    d = np.asarray(a, float) - np.asarray(b, float)
    d = d[~np.isnan(d)]
    if d.size == 0:
        return np.nan, np.nan, np.nan, 0, 0
    rs = np.random.RandomState(seed)
    means = d[rs.randint(0, d.size, size=(iters, d.size))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(d.mean()), float(lo), float(hi), int((d > 0).sum()), int((d < 0).sum())


def rrf(lists, depth=TOPK, k0=60):
    fused = []
    for parts in zip(*lists):
        s = defaultdict(float)
        for part in parts:
            for r, d in enumerate(part):
                s[int(d)] += 1.0 / (k0 + r + 1)
        fused.append([d for d, _ in sorted(s.items(), key=lambda x: (-x[1], x[0]))[:depth]])
    return fused


def l2(x):
    n = np.linalg.norm(x, axis=1, keepdims=True)
    n[n == 0] = 1.0
    return (x / n).astype("float32")


class BM25Index:
    rep = "text"

    def __init__(self, texts, row_ids):
        import bm25s
        self.bm25s = bm25s
        self.row_ids = np.asarray(row_ids)
        self.model = bm25s.BM25()
        self.model.index(bm25s.tokenize(list(texts), stopwords="en", show_progress=False), show_progress=False)

    def search(self, queries, depth=TOPK):
        tok = self.bm25s.tokenize(list(queries), stopwords="en", show_progress=False)
        idx, _ = self.model.retrieve(tok, k=min(depth, len(self.row_ids)), show_progress=False)
        return [list(r) for r in self.row_ids[np.asarray(idx)]]


class DenseIndex:
    def __init__(self, emb, row_ids):
        import faiss
        self.row_ids = np.asarray(row_ids)
        x = np.ascontiguousarray(np.asarray(emb, dtype="float32"))
        self.index = faiss.IndexFlatIP(x.shape[1])
        self.index.add(x)

    def search(self, qvecs, depth=TOPK):
        k = min(depth, len(self.row_ids))
        _, idx = self.index.search(np.ascontiguousarray(qvecs, dtype="float32"), k)
        return [list(r) for r in self.row_ids[idx]]


class SparseIndex:
    def __init__(self, mat, row_ids, query_batch=256):
        self.row_ids = np.asarray(row_ids)
        self.mat_t = mat.T.tocsr().astype("float32")
        self.query_batch = query_batch

    def search(self, qmat, depth=TOPK):
        k = min(depth, len(self.row_ids))
        out = []
        for s in range(0, qmat.shape[0], self.query_batch):
            scores = (qmat[s:s + self.query_batch] @ self.mat_t).toarray()
            part = np.argpartition(-scores, k - 1, axis=1)[:, :k]
            ps = np.take_along_axis(scores, part, axis=1)
            order = np.argsort(-ps, axis=1, kind="stable")
            top = np.take_along_axis(part, order, axis=1)
            out.extend(list(r) for r in self.row_ids[top])
        return out


class ColbertIndex:
    def __init__(self, rep, row_ids, device, gpu_budget_gb=None, work_elems=2.5e8):
        import torch
        self.torch = torch
        self.device = device
        self.row_ids = np.asarray(row_ids)
        flat, lengths = rep
        offsets = np.concatenate([[0], np.cumsum(lengths)])
        order = np.argsort(lengths, kind="stable")
        self.work_elems = work_elems
        total = sum(int(l) for l in lengths) * flat.shape[1] * 2 / 2**30
        budget = gpu_budget_gb if gpu_budget_gb is not None else max(0.0, vram_gb() * 0.5)
        self.store_device = device if device == "cuda" and total * 1.3 < budget else "cpu"
        self.dtype = torch.float16 if device == "cuda" else torch.float32
        self.blocks = []
        block = 512
        for s in range(0, len(order), block):
            ix = order[s:s + block]
            lmax = int(max(lengths[i] for i in ix))
            pad = np.zeros((len(ix), lmax, flat.shape[1]), dtype=np.float16)
            mask = np.zeros((len(ix), lmax), dtype=bool)
            for j, i in enumerate(ix):
                L = int(lengths[i])
                pad[j, :L] = flat[offsets[i]:offsets[i] + L]
                mask[j, :L] = True
            self.blocks.append((ix, torch.from_numpy(pad).to(self.store_device, dtype=self.dtype), torch.from_numpy(mask).to(self.store_device)))

    def search(self, qreps, depth=TOPK, query_batch=16):
        torch = self.torch
        k = min(depth, len(self.row_ids))
        out = []
        for s in range(0, len(qreps), query_batch):
            qs = qreps[s:s + query_batch]
            lq = max(len(q) for q in qs)
            qpad = np.zeros((len(qs), lq, qs[0].shape[1]), dtype=np.float32)
            qmask = np.zeros((len(qs), lq), dtype=bool)
            for j, q in enumerate(qs):
                qpad[j, :len(q)] = q
                qmask[j, :len(q)] = True
            qt = torch.from_numpy(qpad).to(self.device, dtype=self.dtype)
            qm = torch.from_numpy(qmask).to(self.device)
            scores = torch.empty((len(qs), len(self.row_ids)), dtype=torch.float32, device=self.device)
            with torch.no_grad():
                for ix, d, m in self.blocks:
                    d = d.to(self.device, non_blocking=True)
                    m = m.to(self.device, non_blocking=True)
                    nb, ld, dim = d.shape
                    step = max(1, int(self.work_elems // max(1, len(qs) * lq * ld)))
                    for b0 in range(0, nb, step):
                        dd = d[b0:b0 + step]
                        mm = m[b0:b0 + step]
                        sim = torch.matmul(qt.reshape(-1, dim), dd.reshape(-1, dim).T).reshape(len(qs), lq, dd.shape[0], ld)
                        sim = sim.masked_fill(~mm[None, None, :, :], float("-inf"))
                        mx = sim.max(dim=3).values
                        mx = mx.masked_fill(~qm[:, :, None], 0.0)
                        scores[:, torch.as_tensor(ix[b0:b0 + step], device=self.device)] = mx.sum(dim=1).float()
            top = torch.topk(scores, k, dim=1).indices.cpu().numpy()
            out.extend(list(r) for r in self.row_ids[top])
        return out


class STDense:
    rep = "dense"

    def __init__(self, cfg, device, fp16, batch_scale):
        from sentence_transformers import SentenceTransformer
        self.cfg = cfg
        self.bs = max(1, int(cfg.get("batch", 32) * batch_scale))
        kw = {"device": device, "trust_remote_code": bool(cfg.get("trust_remote_code", False))}
        half = device == "cuda" and fp16 and cfg.get("dtype") != "float32"
        if half:
            import torch
            kw["model_kwargs"] = {"torch_dtype": torch.float16}
        try:
            self.model = SentenceTransformer(cfg["model"], **kw)
        except TypeError:
            kw.pop("model_kwargs", None)
            self.model = SentenceTransformer(cfg["model"], **kw)
            if half:
                self.model.half()
        if cfg.get("max_len"):
            self.model.max_seq_length = int(cfg["max_len"])

    def _enc(self, texts, kwargs, progress):
        v = self.model.encode(list(texts), batch_size=self.bs, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=progress, **kwargs)
        return np.ascontiguousarray(np.asarray(v, dtype="float32"))

    def encode_queries(self, texts):
        pre = self.cfg.get("query_prefix") or ""
        return self._enc([pre + t for t in texts], self.cfg.get("query_kwargs") or {}, False)

    def encode_docs(self, texts):
        pre = self.cfg.get("doc_prefix") or ""
        return self._enc([pre + t for t in texts], self.cfg.get("doc_kwargs") or {}, True)


class _HFSparseBase:
    rep = "sparse"

    def _batches(self, texts, progress):
        order = np.argsort([-len(t) for t in texts], kind="stable")
        n_b = math.ceil(len(texts) / self.bs)
        t0 = time.time()
        for b, s in enumerate(range(0, len(texts), self.bs)):
            ix = order[s:s + self.bs]
            if progress and (b % 100 == 0 or b == n_b - 1):
                print(f"  batch {b + 1}/{n_b}  {time.time() - t0:.0f}s")
            yield ix, [texts[i] for i in ix]

    def _to_csr(self, parts, n):
        from scipy import sparse
        rows, cols, vals = [], [], []
        for ix, (r, c, v) in parts:
            rows.append(np.asarray(ix)[r])
            cols.append(c)
            vals.append(v)
        if not rows:
            return sparse.csr_matrix((n, self.vocab), dtype=np.float32)
        return sparse.csr_matrix((np.concatenate(vals).astype(np.float32), (np.concatenate(rows), np.concatenate(cols))), shape=(n, self.vocab))


class SpladeEncoder(_HFSparseBase):
    def __init__(self, cfg, device, fp16, batch_scale):
        import torch
        from transformers import AutoTokenizer, AutoModelForMaskedLM
        self.torch = torch
        self.cfg = cfg
        self.device = device
        self.bs = max(1, int(cfg.get("batch", 16) * batch_scale))
        self.tok = AutoTokenizer.from_pretrained(cfg["model"])
        dtype = torch.float16 if device == "cuda" and fp16 else torch.float32
        self.model = AutoModelForMaskedLM.from_pretrained(cfg["model"], torch_dtype=dtype).to(device).eval()
        self.vocab = self.model.config.vocab_size

    def _run(self, texts, max_len, progress):
        torch = self.torch
        parts = []
        for ix, batch in self._batches(texts, progress):
            enc = self.tok(batch, truncation=True, padding=True, max_length=max_len, return_tensors="pt").to(self.device)
            with torch.no_grad():
                logits = self.model(**enc).logits
                w = torch.log1p(torch.relu(logits.float())) * enc["attention_mask"].unsqueeze(-1)
                w = w.max(dim=1).values
            nz = torch.nonzero(w > 0, as_tuple=True)
            parts.append((ix, (nz[0].cpu().numpy(), nz[1].cpu().numpy(), w[nz].cpu().numpy())))
        return self._to_csr(parts, len(texts))

    def encode_queries(self, texts):
        return self._run(list(texts), int(self.cfg.get("query_max_len", 64)), False)

    def encode_docs(self, texts):
        return self._run(list(texts), int(self.cfg.get("max_len", 512)), True)


class BGEM3SparseEncoder(_HFSparseBase):
    def __init__(self, cfg, device, fp16, batch_scale):
        import torch
        from transformers import AutoTokenizer, AutoModel
        from huggingface_hub import hf_hub_download
        self.torch = torch
        self.cfg = cfg
        self.device = device
        self.bs = max(1, int(cfg.get("batch", 16) * batch_scale))
        self.tok = AutoTokenizer.from_pretrained(cfg["model"])
        dtype = torch.float16 if device == "cuda" and fp16 else torch.float32
        self.model = AutoModel.from_pretrained(cfg["model"], torch_dtype=dtype).to(device).eval()
        self.linear = torch.nn.Linear(self.model.config.hidden_size, 1)
        local = Path(cfg["model"]) / "sparse_linear.pt"
        state = torch.load(local if local.exists() else hf_hub_download(cfg["model"], "sparse_linear.pt"), map_location="cpu")
        self.linear.load_state_dict(state)
        self.linear = self.linear.to(device=device, dtype=dtype).eval()
        self.vocab = len(self.tok)
        self.special = torch.tensor(sorted({i for i in (self.tok.cls_token_id, self.tok.eos_token_id, self.tok.pad_token_id, self.tok.unk_token_id) if i is not None}), device=device)

    def _run(self, texts, max_len, progress):
        torch = self.torch
        parts = []
        for ix, batch in self._batches(texts, progress):
            enc = self.tok(batch, truncation=True, padding=True, max_length=max_len, return_tensors="pt").to(self.device)
            with torch.no_grad():
                h = self.model(**enc).last_hidden_state
                w = torch.relu(self.linear(h)).squeeze(-1).float()
                ids = enc["input_ids"]
                valid = enc["attention_mask"].bool() & ~torch.isin(ids, self.special)
                w = w * valid
                dense = torch.zeros((ids.shape[0], self.vocab), dtype=torch.float32, device=self.device)
                dense.scatter_reduce_(1, ids, w, reduce="amax", include_self=True)
            nz = torch.nonzero(dense > 0, as_tuple=True)
            parts.append((ix, (nz[0].cpu().numpy(), nz[1].cpu().numpy(), dense[nz].cpu().numpy())))
            del dense
        return self._to_csr(parts, len(texts))

    def encode_queries(self, texts):
        return self._run(list(texts), int(self.cfg.get("query_max_len", 64)), False)

    def encode_docs(self, texts):
        return self._run(list(texts), int(self.cfg.get("max_len", 512)), True)


class ColbertEncoder:
    rep = "colbert"

    def __init__(self, cfg, device, fp16, batch_scale):
        from pylate import models
        self.cfg = cfg
        self.bs = max(1, int(cfg.get("batch", 32) * batch_scale))
        self.model = models.ColBERT(model_name_or_path=cfg["model"], device=device,
                                    document_length=int(cfg.get("max_len", 512)), query_length=int(cfg.get("query_len", 32)))
        if device == "cuda" and fp16:
            self.model.half()

    def encode_queries(self, texts):
        embs = self.model.encode(list(texts), batch_size=self.bs, is_query=True, show_progress_bar=False, convert_to_numpy=True)
        return [np.asarray(e, dtype=np.float32) for e in embs]

    def encode_docs(self, texts):
        embs = self.model.encode(list(texts), batch_size=self.bs, is_query=False, show_progress_bar=True, convert_to_numpy=True)
        lengths = np.asarray([len(e) for e in embs], dtype=np.int64)
        flat = np.concatenate([np.asarray(e, dtype=np.float16) for e in embs]) if len(embs) else np.zeros((0, 1), np.float16)
        return flat, lengths


class RateLimiter:
    def __init__(self, rpm=None, tpm=None):
        self.rpm = rpm
        self.tpm = tpm
        self.events = deque()

    def wait(self, tokens):
        while True:
            now = time.time()
            while self.events and now - self.events[0][0] >= 60:
                self.events.popleft()
            used = sum(t for _, t in self.events)
            ok_r = not self.rpm or len(self.events) < self.rpm
            ok_t = not self.tpm or not self.events or used + tokens <= self.tpm
            if ok_r and ok_t:
                self.events.append((now, tokens))
                return
            time.sleep(max(0.5, 60 - (now - self.events[0][0]) + 0.2))


def approx_tokens(text):
    return int(len(text) / 4 * 1.15) + 4


class APIDense:
    rep = "dense"

    def __init__(self, cfg):
        import requests
        self.cfg = cfg
        self.session = requests.Session()
        self.key = env(cfg["key_env"]) if cfg.get("key_env") else None
        rpm = int(env(cfg["key"].upper() + "_RPM", cfg.get("rpm") or 0)) or None
        tpm = int(env(cfg["key"].upper() + "_TPM", cfg.get("tpm") or 0)) or None
        self.limiter = RateLimiter(rpm, tpm)
        self.max_batch = int(cfg.get("batch", 64))
        self.max_req_tokens = int(cfg.get("max_request_tokens") or (tpm * 0.9 if tpm else 100000))

    def _post(self, url, headers, payload):
        last = None
        for attempt in range(10):
            try:
                r = self.session.post(url, headers=headers, json=payload, timeout=300)
            except Exception as ex:
                last = ex
                time.sleep(min(90, 2 ** attempt))
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                last = f"HTTP {r.status_code}: {r.text[:300]}"
                time.sleep(min(90, 5 * 2 ** attempt))
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"{self.cfg['key']} HTTP {r.status_code}: {r.text[:400]}")
            return r.json()
        raise RuntimeError(f"{self.cfg['key']} failed after retries: {last}")

    def _call(self, texts, kind):
        c = self.cfg
        k = c["kind"]
        if k == "gemini":
            task = "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT"
            req = {"model": f"models/{c['model']}", "content": {"parts": [{"text": t}]}, "taskType": task}
            if c.get("dim"):
                req["outputDimensionality"] = int(c["dim"])
            data = self._post(f"https://generativelanguage.googleapis.com/v1beta/models/{c['model']}:batchEmbedContents",
                              {"Content-Type": "application/json", "x-goog-api-key": self.key},
                              {"requests": [dict(req, content={"parts": [{"text": t}]}) for t in texts]})
            return [e["values"] for e in data["embeddings"]]
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"}
        if k == "voyage":
            payload = {"model": c["model"], "input": texts, "input_type": "query" if kind == "query" else "document"}
            if c.get("dim"):
                payload["output_dimension"] = int(c["dim"])
            data = self._post("https://api.voyageai.com/v1/embeddings", headers, payload)
            return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        if k == "cohere":
            data = self._post("https://api.cohere.com/v2/embed", headers, {
                "model": c["model"], "texts": texts, "embedding_types": ["float"],
                "input_type": "search_query" if kind == "query" else "search_document"})
            return data["embeddings"]["float"]
        if k == "jina":
            data = self._post("https://api.jina.ai/v1/embeddings", headers, {
                "model": c["model"], "input": texts, "task": "retrieval.query" if kind == "query" else "retrieval.passage", "normalized": True})
            return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        if k == "openai":
            data = self._post(f'{c["base_url"].rstrip("/")}/embeddings', headers, {"model": c["model"], "input": texts})
            return [d["embedding"] for d in sorted(data["data"], key=lambda d: d["index"])]
        raise ValueError(k)

    def _embed(self, texts, kind, progress):
        out = []
        batch, btok = [], 0
        t0 = time.time()
        sent = 0

        def flush(b, bt):
            self.limiter.wait(bt)
            out.extend(self._call(b, kind))

        for t in texts:
            tt = approx_tokens(t)
            if batch and (len(batch) >= self.max_batch or btok + tt > self.max_req_tokens):
                flush(batch, btok)
                sent += len(batch)
                if progress and sent % (self.max_batch * 20) < self.max_batch:
                    print(f"  {sent:,}/{len(texts):,} texts  {time.time() - t0:.0f}s")
                batch, btok = [], 0
            batch.append(t)
            btok += tt
        if batch:
            flush(batch, btok)
        return l2(np.asarray(out, dtype="float32"))

    def encode_queries(self, texts):
        return self._embed([(self.cfg.get("query_prefix") or "") + t for t in texts], "query", False)

    def encode_docs(self, texts):
        texts = [(self.cfg.get("doc_prefix") or "") + t for t in texts]
        print(f"  {self.cfg['key']}: about {sum(approx_tokens(t) for t in texts) / 1e6:.2f}M tokens to send")
        return self._embed(texts, "doc", True)


def make_encoder(cfg, device, fp16, batch_scale):
    k = cfg["kind"]
    if k == "st":
        return STDense(cfg, device, fp16, batch_scale)
    if k == "splade":
        return SpladeEncoder(cfg, device, fp16, batch_scale)
    if k == "bgem3_sparse":
        return BGEM3SparseEncoder(cfg, device, fp16, batch_scale)
    if k == "colbert":
        return ColbertEncoder(cfg, device, fp16, batch_scale)
    if k in ("gemini", "voyage", "cohere", "jina", "openai"):
        return APIDense(cfg)
    raise ValueError(f"unknown kind {k}")


def cache_key(cfg, corpus, text_view):
    ident = {k: cfg.get(k) for k in ("kind", "model", "doc_prefix", "doc_kwargs", "max_len", "dim")}
    raw = json.dumps(ident, sort_keys=True, default=str) + text_view + corpus.data_hash["chunks"]
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _save_rep(path, rep, kind):
    if kind == "dense":
        np.save(path, rep)
    elif kind == "sparse":
        from scipy import sparse
        sparse.save_npz(path, rep)
    else:
        np.savez(path, flat=rep[0], lengths=rep[1])


def _load_rep(path, kind):
    if kind == "dense":
        return np.load(path)
    if kind == "sparse":
        from scipy import sparse
        return sparse.load_npz(path).tocsr()
    z = np.load(path)
    return z["flat"], z["lengths"]


def _ext(kind):
    return {"dense": ".npy", "sparse": ".npz", "colbert": ".npz"}[kind]


def _concat(reps, kind):
    if kind == "dense":
        return np.concatenate(reps)
    if kind == "sparse":
        from scipy import sparse
        return sparse.vstack(reps).tocsr()
    return np.concatenate([r[0] for r in reps]), np.concatenate([r[1] for r in reps])


def subset_rep(rep, kind, idx):
    idx = np.asarray(idx)
    if kind in ("dense", "sparse"):
        return rep[idx]
    flat, lengths = rep
    offsets = np.concatenate([[0], np.cumsum(lengths)])
    sel = lengths[idx]
    flat_sel = np.concatenate([flat[offsets[i]:offsets[i] + lengths[i]] for i in idx]) if len(idx) else flat[:0]
    return flat_sel, sel


def encode_corpus(enc, cfg, corpus, rows, cdir, text_view="index_text", shard=4096):
    kind = enc.rep
    key = cache_key(cfg, corpus, text_view)
    rows = np.asarray(rows)
    scope = "full" if len(rows) == len(corpus) else f"sub{len(rows)}"
    base = f"{cfg['key']}_{key}"
    final = cdir / f"{base}_{scope}{_ext(kind)}"
    full = cdir / f"{base}_full{_ext(kind)}"
    meta_path = cdir / f"{base}_{scope}_meta.json"
    if full.exists():
        rep = _load_rep(full, kind)
        meta_full = cdir / f"{base}_full_meta.json"
        meta = json.loads(meta_full.read_text()) if meta_full.exists() else {}
        print(f"  cached: {full.name}")
        return subset_rep(rep, kind, rows) if scope != "full" else rep, dict(meta, cached=True)
    if final.exists():
        print(f"  cached: {final.name}")
        return _load_rep(final, kind), dict(json.loads(meta_path.read_text()) if meta_path.exists() else {}, cached=True)
    parts_dir = cdir / f"{base}_{scope}_parts"
    parts_dir.mkdir(parents=True, exist_ok=True)
    texts = corpus.chunks[text_view].to_numpy()[rows].tolist()
    secs = 0.0
    n_parts = math.ceil(len(rows) / shard)
    for p in range(n_parts):
        part = parts_dir / f"part_{p:05d}{_ext(kind)}"
        if part.exists():
            continue
        t0 = time.time()
        rep = enc.encode_docs(texts[p * shard:(p + 1) * shard])
        secs += time.time() - t0
        _save_rep(part, rep, kind)
        timing = parts_dir / "timing.json"
        tt = json.loads(timing.read_text()) if timing.exists() else {}
        tt[str(p)] = time.time() - t0
        timing.write_text(json.dumps(tt))
        print(f"  shard {p + 1}/{n_parts} saved ({time.time() - t0:.0f}s)")
    timing = parts_dir / "timing.json"
    total_secs = sum(json.loads(timing.read_text()).values()) if timing.exists() else secs
    rep = _concat([_load_rep(parts_dir / f"part_{p:05d}{_ext(kind)}", kind) for p in range(n_parts)], kind)
    _save_rep(final, rep, kind)
    dim = rep.shape[1] if kind != "colbert" else rep[0].shape[1]
    meta = {"encode_seconds": total_secs, "n_chunks": int(len(rows)), "dim": int(dim), "scope": scope,
            "chunks_per_second": len(rows) / total_secs if total_secs else None, "bytes": int(final.stat().st_size)}
    meta_path.write_text(json.dumps(meta, indent=2))
    shutil.rmtree(parts_dir, ignore_errors=True)
    return rep, dict(meta, cached=False)


class Retriever:
    def __init__(self, cfg, corpus, device="cpu", fp16=False, batch_scale=1.0, cdir=None, text_view="index_text", colbert_gpu_gb=None):
        self.cfg = cfg
        self.key = cfg["key"]
        self.corpus = corpus
        self.device = device
        self.text_view = text_view
        self.cdir = cdir
        self.colbert_gpu_gb = colbert_gpu_gb
        self.indexes = {}
        self.meta = {}
        t0 = time.time()
        self.enc = None if cfg["kind"] == "bm25" else make_encoder(cfg, device, fp16, batch_scale)
        self.meta["model_load_s"] = time.time() - t0
        self.rep = "text" if self.enc is None else self.enc.rep

    def prepare(self, settings):
        rows_needed = np.unique(np.concatenate([self.corpus.setting_rows[s] for s in settings]))
        t0 = time.time()
        if self.enc is None:
            for s in settings:
                r = self.corpus.setting_rows[s]
                self.indexes[s] = BM25Index(self.corpus.chunks[self.text_view].to_numpy()[r].tolist(), r)
            self.meta.update({"encode_seconds": time.time() - t0, "dim": None, "cached": False})
            return self
        rep, meta = encode_corpus(self.enc, self.cfg, self.corpus, rows_needed, self.cdir, self.text_view)
        self.meta.update(meta)
        pos = np.full(len(self.corpus), -1)
        pos[rows_needed] = np.arange(len(rows_needed))
        for s in settings:
            r = self.corpus.setting_rows[s]
            sub = subset_rep(rep, self.rep, pos[r]) if len(r) != len(rows_needed) else rep
            if self.rep == "dense":
                self.indexes[s] = DenseIndex(sub, r)
            elif self.rep == "sparse":
                self.indexes[s] = SparseIndex(sub, r)
            else:
                self.indexes[s] = ColbertIndex(sub, r, self.device, self.colbert_gpu_gb)
        del rep
        gc.collect()
        self.meta["index_seconds"] = time.time() - t0
        return self

    def encode_queries(self, texts):
        if self.enc is None:
            return list(texts)
        return self.enc.encode_queries(list(texts))

    def search(self, setting, qrep, depth=TOPK):
        return self.indexes[setting].search(qrep, depth)

    def query(self, setting, texts, depth=TOPK):
        return self.search(setting, self.encode_queries(texts), depth)

    def close(self):
        self.indexes = {}
        self.enc = None
        free_memory()


def rows_to_ids(corpus, lists):
    return [corpus.ids[np.asarray(l, dtype=int)].tolist() for l in lists]


def score_runs(corpus, Q, lists_by_key):
    recs = []
    for (setting, retriever), lists in lists_by_key.items():
        ids = rows_to_ids(corpus, lists)
        for i, (ranked, gold) in enumerate(zip(ids, Q.gold_ids)):
            if not gold:
                continue
            r = score_list(ranked, gold)
            r.update(setting=setting, retriever=retriever, qi=i)
            recs.append(r)
    df = pd.DataFrame(recs)
    return df.merge(Q[["qid", "split", "context_dependent"]].reset_index().rename(columns={"index": "qi"}), on="qi")


def ensure_dirs(*paths):
    for p in paths:
        Path(p).mkdir(parents=True, exist_ok=True)


def plan_models(catalog, profile, mode, override=None):
    by_key = {e["key"]: e for e in catalog}
    keys = [k.strip() for k in override.split(",") if k.strip()] if override else profile["quick_embedders" if mode == "quick" else "embedders"]
    plan, skipped = [], []
    vram = vram_gb()
    for k in keys:
        if k not in by_key:
            raise ValueError(f"unknown embedder key '{k}'")
        cfg = resolve_cfg(by_key[k])
        if cfg["provider"] == "api" and not env(cfg["key_env"]):
            skipped.append({"key": k, "reason": f"set {cfg['key_env']} to run it"})
            continue
        if cfg.get("min_vram_gb") and vram < cfg["min_vram_gb"]:
            skipped.append({"key": k, "reason": f"needs {cfg['min_vram_gb']} GB VRAM, this machine has {vram:.1f}"})
            continue
        if mode == "quick":
            settings = ["questions_only"]
        elif cfg["provider"] == "api":
            settings = [s for s in profile["api_settings"] if s in profile["settings"]]
        else:
            fm = profile.get("full_corpus_models", "all")
            settings = [s for s in profile["settings"] if s == "questions_only" or fm == "all" or k in fm]
        cfg["settings"] = settings
        plan.append(cfg)
    return plan, pd.DataFrame(skipped)


class Ollama:
    def __init__(self, host="http://127.0.0.1:11434", timeout=600, num_ctx=4096):
        import requests
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.num_ctx = num_ctx
        self.session = requests.Session()

    def alive(self):
        try:
            return self.session.get(f"{self.host}/api/tags", timeout=5).status_code == 200
        except Exception:
            return False

    def models(self):
        r = self.session.get(f"{self.host}/api/tags", timeout=10)
        return [m["name"] for m in r.json().get("models", [])]

    def pull(self, name):
        if any(m == name or m == f"{name}:latest" for m in self.models()):
            return "present"
        r = self.session.post(f"{self.host}/api/pull", json={"model": name, "stream": False}, timeout=None)
        r.raise_for_status()
        return r.json().get("status", "ok")

    def unload(self, name):
        try:
            self.session.post(f"{self.host}/api/generate", json={"model": name, "keep_alive": 0}, timeout=60)
        except Exception:
            pass

    def chat_json(self, model, system, user, schema, temperature=0.7, think=None, retries=3, seed=None):
        payload = {"model": model, "stream": False, "format": schema, "keep_alive": "30m",
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                   "options": {"temperature": temperature, "num_ctx": self.num_ctx}}
        if seed is not None:
            payload["options"]["seed"] = int(seed)
        if think is not None:
            payload["think"] = bool(think)
        last = None
        for attempt in range(retries):
            try:
                r = self.session.post(f"{self.host}/api/chat", json=payload, timeout=self.timeout)
                if r.status_code >= 400:
                    last = f"HTTP {r.status_code}: {r.text[:300]}"
                    if "think" in r.text and "think" in payload:
                        payload.pop("think")
                    time.sleep(2 * (attempt + 1))
                    continue
                content = r.json()["message"]["content"]
                content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
                return json.loads(content)
            except Exception as ex:
                last = f"{type(ex).__name__}: {ex}"
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"ollama {model} failed: {last}")
