"""Train on NVIDIA's preference split and evaluate the four-way MCQ test split."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Callable, Iterator
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from nina.ranking import ReplyRanker, ToolSpec, choose_candidate, default_ranker, dot, features

LABELS = ("direct", "tool_call", "request_for_info", "cannot_answer")
SEED = 41


def records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            yield json.loads(line)


def tool_specs(raw: list[Any]) -> list[ToolSpec]:
    return [ToolSpec.from_schema(json.loads(t) if isinstance(t, str) else t) for t in raw]


def question_key(question: str) -> str:
    return " ".join(question.casefold().split())


def fit(path: Path, excluded: set[str]) -> tuple[ReplyRanker, list[float]]:
    pairs, validation = [], []
    excluded_count = 0
    for row in records(path):
        question = row["messages"][0]["content"]
        key = question_key(question)
        if key in excluded:
            excluded_count += 1
            continue
        tools = tool_specs(row["tools"])
        pair = [
            features(question, row[field]["content"], tools)
            for field in ("chosen_response", "rejected_response")
        ]
        # Keep all ratings of the same normalized question on the same side.
        group = int.from_bytes(hashlib.sha256(key.encode()).digest()[:4], "big")
        (validation if group % 10 == 0 else pairs).append(pair)
    if not pairs or not validation:
        raise ValueError("training requires examples in both question groups")
    train = np.asarray(pairs)
    valid = np.asarray(validation)
    print(f"Preference pairs: {len(train)} train, {len(valid)} validation")
    print(f"Excluded {excluded_count} preference pairs with an evaluation question")

    rng = np.random.default_rng(SEED)
    width, hidden = train.shape[-1], 24
    matrix = rng.normal(0, 1 / np.sqrt(width), (width, hidden))
    bias = np.zeros(hidden)
    output = rng.normal(0, 1 / np.sqrt(hidden), hidden)
    linear = np.zeros(width)
    best_loss = best_linear_loss = float("inf")
    best_network = (matrix.copy(), bias.copy(), output.copy())
    best_linear = linear.copy()
    for _ in range(100):
        indices = rng.permutation(len(train))
        for start in range(0, len(train), 64):
            chosen, rejected = train[indices[start : start + 64]].transpose(1, 0, 2)
            pos = np.tanh(chosen @ matrix + bias)
            neg = np.tanh(rejected @ matrix + bias)
            # Logistic pairwise loss on the score difference, sharing both layers.
            gain = 1 / (1 + np.exp(np.clip((pos - neg) @ output, -50, 50)))
            upstream = gain[:, None] * output
            dpos = upstream * (1 - pos**2)
            dneg = upstream * (1 - neg**2)
            step = 0.05 / len(chosen)
            matrix += step * (chosen.T @ dpos - rejected.T @ dneg)
            bias += step * (dpos - dneg).sum(axis=0)
            output += step * ((pos - neg).T @ gain)

            diff = chosen - rejected
            linear_gain = 1 / (1 + np.exp(np.clip(diff @ linear, -50, 50)))
            linear += step * (diff.T @ linear_gain)

        predicted = np.tanh(valid @ matrix + bias) @ output
        loss = np.logaddexp(0, predicted[:, 1] - predicted[:, 0]).mean()
        if loss < best_loss:
            best_loss = loss
            best_network = (matrix.copy(), bias.copy(), output.copy())
        linear_loss = np.logaddexp(0, (valid[:, 1] - valid[:, 0]) @ linear).mean()
        if linear_loss < best_linear_loss:
            best_linear_loss = linear_loss
            best_linear = linear.copy()

    matrix, bias, output = best_network
    print(f"Validation preference loss: linear {best_linear_loss:.4f}, FNN {best_loss:.4f}")
    return ReplyRanker(matrix.T.tolist(), bias.tolist(), output.tolist()), best_linear.tolist()


Choose = Callable[[str, list[str], list[ToolSpec]], str]


def evaluate(path: Path, models: dict[str, Choose]) -> None:
    matrices = {name: np.zeros((4, 4), dtype=int) for name in models}
    for row in records(path):
        question, tools = row["question"], tool_specs(row["tools"])
        answers = [row["answers"][label] for label in LABELS]
        gold = LABELS.index(row["correct_answer"])
        for name, choose in models.items():
            reply = choose(question, answers, tools)
            matrices[name][gold, answers.index(reply)] += 1
    for name, matrix in matrices.items():
        if not matrix.sum():
            raise ValueError("the MCQ test file is empty")
        total = matrix.sum(axis=0) + matrix.sum(axis=1)
        # sklearn's macro average uses the union of observed and predicted labels.
        present = total > 0
        f1 = 2 * matrix.diagonal()[present] / total[present]
        correct, samples = matrix.trace(), matrix.sum()
        print(
            f"{name}: {correct}/{samples} top-1 ({correct / samples:.2%}), macro-F1 {f1.mean():.2%}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, help="official train preference JSONL")
    parser.add_argument("--test", type=Path, help="official test MCQ JSONL")
    parser.add_argument("--output", type=Path, help="save fitted FNN weights")
    args = parser.parse_args()
    if not (args.train or args.test) or (args.output and not args.train):
        parser.error("specify --train and/or --test; --output requires --train")

    models: dict[str, Choose] = {}
    if args.train:
        excluded = (
            {question_key(row["question"]) for row in records(args.test)} if args.test else set()
        )
        ranker, linear = fit(args.train, excluded)

        def choose_linear(question: str, candidates: list[str], tools: list[ToolSpec]) -> str:
            return choose_candidate(
                candidates, tools, lambda r: dot(linear, features(question, r, tools))
            )

        models["Linear baseline"] = choose_linear
        if args.output:
            args.output.write_text(json.dumps(asdict(ranker)) + "\n", encoding="utf-8")
    else:
        _, ranker = default_ranker()
    models["NINA FNN"] = ranker.choose
    if args.test:
        evaluate(args.test, models)


if __name__ == "__main__":
    main()
