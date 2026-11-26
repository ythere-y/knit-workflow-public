"""纯合成色块格点研究；不是针织物渲染、恒强色码转换或生产适配器。"""
from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import platform
from pathlib import Path

import numpy as np
import PIL
from PIL import Image

PALETTE = np.array([[235, 220, 190], [45, 65, 95], [180, 55, 60]], dtype=float)
H, W, SCALE = 32, 40, 8


def pattern():
    """包含大色块、单格宽线和孤立点；类2专门测量细节损失。"""
    grid = np.zeros((H, W), dtype=np.uint8)
    grid[4:14, 5:16] = 1
    grid[18:28, 25:36] = 1
    grid[3:29, 20] = 2
    grid[16, 3:37] = 2
    grid[2, 2] = grid[29, 37] = 2
    return grid


def render(grid):
    return np.repeat(np.repeat(PALETTE[grid], SCALE, axis=0), SCALE, axis=1)


def perturb(image, condition, rng):
    """几何扰动只用于测错位敏感性；不模拟真实织物物理过程。"""
    a = image.copy()
    if condition == "shadow":
        a *= np.linspace(0.25, 1.0, a.shape[1])[None, :, None]
    elif condition == "shift_0.75_cell":
        # 裁切原点误差，不用环绕像素作为伪造边界。
        a = a[:, np.clip(np.arange(a.shape[1]) - 6, 0, a.shape[1] - 1)]
    elif condition == "row_warp":
        for y in range(a.shape[0]):
            shift = int(round(8 * np.sin(2 * np.pi * y / a.shape[0])))
            a[y] = image[y, np.clip(np.arange(a.shape[1]) - shift, 0, a.shape[1] - 1)]
    elif condition == "isolated_cell_noise":
        cells = rng.choice(H * W, 40, replace=False)
        for cell in cells:
            y, x = divmod(int(cell), W)
            a[y*SCALE:(y+1)*SCALE, x*SCALE:(x+1)*SCALE] = PALETTE[int(rng.integers(3))]
    elif condition != "clean":
        raise ValueError(condition)
    if condition != "clean":
        a += rng.normal(0, 6, a.shape)
    return np.clip(a, 0, 255)


def cells(image):
    """人为提供正确格数及无透视矩形边界；这不是自动针目检测。"""
    if image.shape != (H*SCALE, W*SCALE, 3):
        raise ValueError("仅接受固定合成实验尺寸")
    return image.reshape(H, SCALE, W, SCALE, 3).mean(axis=(1, 3))


def nearest(samples, palette):
    return ((samples[..., None, :] - palette)**2).sum(axis=-1).argmin(axis=-1)


def quantize(samples):
    """确定性远点初始化的3类K-means；空簇保留旧中心。"""
    points = samples.reshape(-1, 3)
    centers = [points[0]]
    for _ in range(2):
        distance = ((points[:, None, :] - np.array(centers))**2).sum(axis=-1).min(axis=1)
        centers.append(points[distance.argmax()])
    centers = np.array(centers)
    for _ in range(50):
        labels = nearest(points, centers)
        updated = np.array([points[labels == k].mean(axis=0) if (labels == k).any() else centers[k] for k in range(3)])
        if np.allclose(updated, centers, rtol=0, atol=1e-9):
            break
        centers = updated
    labels = nearest(points, centers)
    # 仅用已知参考调色板校准簇号，不接触真值格点，防止用标签最优匹配抬高得分。
    perm = min(itertools.permutations(range(3)), key=lambda p: float(((centers - PALETTE[list(p)])**2).sum()))
    return np.array(perm, dtype=np.uint8)[labels].reshape(H, W)


def majority(grid):
    """3×3多数滤波，平票保留原格；仅作通用平滑消融。"""
    padded = np.pad(grid, 1, mode="edge")
    counts = np.stack([sum(padded[dy:dy+H, dx:dx+W] == k for dy in range(3) for dx in range(3)) for k in range(3)])
    best = counts.argmax(axis=0)
    tie = (counts == counts.max(axis=0)).sum(axis=0) > 1
    best[tie] = grid[tie]
    return best.astype(np.uint8)


def scores(truth, candidate):
    ious = []
    for k in range(3):
        union = ((truth == k) | (candidate == k)).sum()
        ious.append(float(((truth == k) & (candidate == k)).sum() / union) if union else 1.0)
    return {"cell_accuracy": float((truth == candidate).mean()), "macro_iou": float(np.mean(ious)),
            "detail_recall": float((candidate[truth == 2] == 2).mean()), "wrong_cells": int((truth != candidate).sum())}


def save_index_demo(out, truth):
    """相同RGB外观不保证相同索引；两个BMP都不是恒强格式验证样例。"""
    images = []
    for name, grid, palette in [("palette_a.bmp", truth, PALETTE),
                                ("palette_b.bmp", 2-truth, PALETTE[::-1])]:
        image = Image.fromarray(grid.astype(np.uint8))
        image = image.convert("P")
        image.putpalette(palette.astype(np.uint8).flatten().tolist() + [0] * (768-9))
        image.save(out / name)
        with Image.open(out / name) as read:
            images.append((np.array(read), np.array(read.convert("RGB"))))
    return {"same_rgb": bool(np.array_equal(images[0][1], images[1][1])),
            "same_indices": bool(np.array_equal(images[0][0], images[1][0])),
            "hengqiang_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    # 不覆盖已冻结的研究结果。
    args.out.mkdir(parents=True, exist_ok=False)
    truth = pattern()
    records, preview = [], []
    conditions = ["clean", "shadow", "shift_0.75_cell", "row_warp", "isolated_cell_noise"]
    for condition in conditions:
        for seed in range(10):
            image = perturb(render(truth), condition, np.random.default_rng(seed))
            samples = cells(image)
            km = quantize(samples)
            outputs = {"known_palette": nearest(samples, PALETTE), "kmeans": km, "kmeans_majority": majority(km)}
            for method, result in outputs.items():
                records.append({"condition": condition, "seed": seed, "method": method, **scores(truth, result)})
            if seed == 0:
                preview.append(np.concatenate([image] + [render(v) for v in outputs.values()], axis=1))
    with (args.out / "metrics.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n"); writer.writeheader(); writer.writerows(records)
    aggregate = []
    for condition in conditions:
        for method in outputs:
            rows = [r for r in records if r["condition"] == condition and r["method"] == method]
            aggregate.append({"condition": condition, "method": method, "n_noise_seeds": len(rows),
                              **{key: float(np.mean([r[key] for r in rows])) for key in scores(truth, truth)},
                              "cell_accuracy_min": min(r["cell_accuracy"] for r in rows),
                              "cell_accuracy_max": max(r["cell_accuracy"] for r in rows)})
    index_demo = save_index_demo(args.out, truth)
    manifest = {"dataset": "synthetic-color-grid-v1", "real_photos": 0, "distinct_motifs": 1,
                "shape": [H, W], "pixels_per_cell": SCALE, "seeds": list(range(10)),
                "palette": PALETTE.tolist(), "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "python": platform.python_version(), "numpy": np.__version__, "pillow": PIL.__version__,
                "index_demo": index_demo, "results": aggregate}
    (args.out / "summary.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    Image.fromarray(np.concatenate(preview).astype(np.uint8)).save(args.out / "contact-sheet.png")
    # 小型可提交矢量结果图：蓝色为格点准确率，红色为细节召回率。
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="640" viewBox="0 0 1000 640">',
           '<rect width="1000" height="640" fill="#fff"/>',
           '<g font-family="sans-serif" font-size="13"><text x="20" y="25">Synthetic grid only | blue: cell accuracy | red: detail recall | 10 noise seeds, 1 motif</text>']
    for i, row in enumerate(aggregate):
        y = 48 + i*37
        svg += [f'<text x="20" y="{y+13}">{row["condition"]} / {row["method"]}</text>',
                f'<rect x="390" y="{y}" width="{row["cell_accuracy"]*430:.2f}" height="10" fill="#2765c2"/>',
                f'<rect x="390" y="{y+12}" width="{row["detail_recall"]*430:.2f}" height="10" fill="#c94444"/>',
                f'<text x="835" y="{y+15}">{row["cell_accuracy"]:.3f} / {row["detail_recall"]:.3f}</text>']
    svg += ['</g></svg>']
    (args.out / "ablation.svg").write_text("\n".join(svg)+"\n", encoding="utf-8")
    print(json.dumps({"records": len(records), "index_demo": index_demo, "results": aggregate}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
