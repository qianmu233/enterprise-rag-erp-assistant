"""Compare bank retrieval on identical chunks, keeping historic holdout labels out of calibration."""
import argparse
from hashlib import file_digest
import json
from math import log2
from pathlib import Path
from statistics import fmean
from time import perf_counter

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from eval_bank import BANK_COMMIT, bm25, corpus, doc_ranks, metrics, order, pg_experiment, rerank, rrf, split

PREFIX = "为这个句子生成表示以用于检索相关文章："
CANDIDATES = 40
RERANK_DEPTH = 12
NEGATIVES = {
    "calibration": ("公司停车场的电动车充电桩收费标准是多少？", "人力资源部门节日礼品什么时候寄出？",
                    "地铁三号线末班车几点？", "儿童绘画比赛的报名平台是什么？",
                    "这家银行的屋顶光伏总发电量是多少？", "总部自动售货机支持哪种饮料充值卡？"),
    "independent": ("员工食堂晚餐的素食菜单和价格是多少？", "市图书馆古籍扫描预约每天开放几次？",
                    "大厦防鸟网的采购单编号是什么？", "这家银行允许携带宠物乘坐内部班车吗？",
                    "国际空间站的补给货物在哪个机场转运？", "成都地铁七号线周末是否延长运营？",
                    "办公楼楼顶无线电天线安装在哪个房间？", "员工运动会游泳赛的泳道尺寸是多少？"),
}


def elapsed(start):
    return (perf_counter() - start) * 1000


def digest(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def distribution(samples):
    if not samples:
        return {}
    return {"mean_ms": fmean(samples), "p95_ms": float(np.percentile(samples, 95)),
            "p99_ms": float(np.percentile(samples, 99))}


class Onnx:
    def __init__(self, directory, maximum, threads):
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(directory / "model_quantized.onnx"), sess_options=options,
                                           providers=["CPUExecutionProvider"])
        self.inputs = [spec.name for spec in self.session.get_inputs()]
        self.tokenizer = Tokenizer.from_file(str(directory / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=maximum)
        self.tokenizer.enable_padding()

    def predict(self, items):
        batch = self.tokenizer.encode_batch(items)
        ids = np.asarray([item.ids for item in batch], dtype=np.int64)
        mask = np.asarray([item.attention_mask for item in batch], dtype=np.int64)
        args = {"input_ids": ids, "attention_mask": mask,
                "token_type_ids": np.asarray([item.type_ids for item in batch], dtype=np.int64)}
        return self.session.run(None, {name: args[name] for name in self.inputs})[0]


def unit(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)


def describe(directory):
    return {"revision": (directory / "revision.txt").read_text().strip(),
            "onnx_sha256": digest(directory / "model_quantized.onnx"),
            "tokenizer_sha256": digest(directory / "tokenizer.json")}


def ranked_stats(rows, modes):
    report = metrics(rows, modes, (1, 3, 5, 10))
    for mode in modes:
        for k in (1, 3, 5, 10):
            report[mode][str(k)]["ndcg"] = fmean(
                sum((1 / log2(rank + 2)) for rank, doc in enumerate(row["ranks"][mode][:k]) if doc in row["expected"])
                / sum(1 / log2(rank + 2) for rank in range(min(k, len(row["expected"]))))
                for row in rows)
        report[mode]["latency"] = distribution([row["timings_ms"][mode] for row in rows])
        report[mode]["mean_candidates"] = fmean(row["candidates"][mode] for row in rows)
        report[mode]["mean_context_tokens_at_5"] = fmean(row["context_tokens_at_5"][mode] for row in rows)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path(".local/datasets/bank-rag.zip"))
    parser.add_argument("--models", type=Path, default=Path(".local/round2/models"))
    parser.add_argument("--output", type=Path, default=Path(".local/round2/bank.json"))
    parser.add_argument("--env-file", type=Path, default=Path(".local/retail.env"))
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--pg", action="store_true")
    parser.add_argument("--tune-only", action="store_true")
    args = parser.parse_args()
    chunks, cases, pages = corpus(args.archive)
    partition = split(cases)
    if args.tune_only:
        cases = [case for case in cases if partition[case["id"]] == "tune"]
    lexical = bm25(chunks)
    embed_dir, rank_dir = args.models / "bge-small-zh", args.models / "bge-reranker"
    embed_identity, rerank_identity = describe(embed_dir), describe(rank_dir)
    embed = Onnx(embed_dir, 160, args.threads)
    cross = Onnx(rank_dir, 224, args.threads)
    passages = [chunk[2] for chunk in chunks]
    corpus_cache = args.output.parent / ("bank-docs-" + embed_identity["onnx_sha256"][:12] + "-"
                                          + digest(args.archive)[:12] + ".npy")
    corpus_start = perf_counter()
    if corpus_cache.exists():
        docs = np.load(corpus_cache)
    else:
        docs = np.vstack([unit(embed.predict(passages[start:start + 32])[:, 0, :])
                          for start in range(0, len(passages), 32)])
        np.save(corpus_cache, docs)
    corpus_ms = elapsed(corpus_start)
    assert len(docs) == len(passages)
    # Count only non-padding positions to represent the selected context.
    real_counts = [sum(item.attention_mask) for item in embed.tokenizer.encode_batch(passages)]
    modes = ("keyword", "bge_vector", "rrf", "rrf_terms", "rrf_cross")
    rows, queries = [], []
    top_scores = []

    def dense(query):
        vector = unit(embed.predict([PREFIX + query])[:, 0, :])[0]
        return vector, docs @ vector

    dense("预热销售问题")
    cross.predict([("预热问题", "文档文本")])
    for sequence, case in enumerate(cases, 1):
        question = case["question"]
        now = perf_counter()
        keyword = order(lexical(question), CANDIDATES, positive=True)
        word_ms = elapsed(now)
        now = perf_counter()
        vector, scores = dense(question)
        bge = order(scores, CANDIDATES)
        bge_ms = elapsed(now)
        queries.append(vector)
        if partition[case["id"]] == "tune":
            top_scores.append(float(scores[bge[0]]))
        now = perf_counter()
        merged = rrf(keyword, bge)
        merge_ms = elapsed(now)
        chosen = merged[:RERANK_DEPTH]
        now = perf_counter()
        terms = rerank(question, chosen, chunks) + merged[RERANK_DEPTH:]
        term_ms = elapsed(now)
        now = perf_counter()
        logits = cross.predict([(question, passages[ix]) for ix in chosen]).reshape(-1)
        rank = [chosen[i] for i in np.argsort(-logits, kind="stable")] + merged[RERANK_DEPTH:]
        cross_ms = elapsed(now)
        ranked = dict(zip(modes, (keyword, bge, merged, terms, rank)))
        timings = dict(zip(modes, (word_ms, bge_ms, word_ms + bge_ms + merge_ms,
                                   word_ms + bge_ms + merge_ms + term_ms, word_ms + bge_ms + merge_ms + cross_ms)))
        rows.append({"id": case["id"], "split": partition[case["id"]], "expected": case["expected"],
                     "ranks": {mode: doc_ranks(ordering, chunks) for mode, ordering in ranked.items()},
                     "timings_ms": timings, "cross_ms": cross_ms, "terms_ms": term_ms,
                     "candidates": {mode: len(ordering) for mode, ordering in ranked.items()},
                     "context_tokens_at_5": {mode: sum(real_counts[ix] for ix in ordering[:5])
                                             for mode, ordering in ranked.items()}})
        if sequence % 50 == 0:
            print(f"{sequence}/{len(cases)}", flush=True)
    threshold = float(np.percentile(top_scores, 5))
    negatives = {stage: [{"question": question, "max_cosine": (score := float(dense(question)[1].max())),
                          "passed_vector_gate": score >= threshold}
                         for question in values] for stage, values in NEGATIVES.items()}
    pg = pg_experiment(chunks, docs, np.asarray(queries), args.env_file) if args.pg else None
    if pg:
        pg["quality"] = {split_name: metrics([
            {"expected": row["expected"], "ranks": {mode: ranking[ix] for mode, ranking in pg["rankings"].items()}}
            for ix, row in enumerate(rows) if row["split"] == split_name], ("exact", "hnsw"), (1, 3, 5, 10))
            for split_name in {row["split"] for row in rows}}
        del pg["rankings"]
    report = {"bank_commit": BANK_COMMIT, "source_sha256": digest(args.archive), "pages": pages,
              "chunks": len(chunks), "corpus_vector_ms": corpus_ms, "bge": embed_identity, "cross": rerank_identity,
              "threads": args.threads, "candidates_per_branch": CANDIDATES, "rerank_depth": RERANK_DEPTH,
              "threshold_calibrated_on_top_score_p5": threshold, "synthetic_no_answer": negatives,
              "cross_stage": distribution([row["cross_ms"] for row in rows]), "pg": pg,
              "splits": {stage: {"cases": len(subset), "scores": ranked_stats(subset, modes)}
                         for stage in ("tune", "test") if (subset := [row for row in rows if row["split"] == stage])},
              "raw": rows}
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({stage: {mode: row["5"] for mode, row in group["scores"].items()}
                      for stage, group in report["splits"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
