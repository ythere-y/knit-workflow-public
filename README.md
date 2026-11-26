# Knit Workflow · 毛衫制版工作流

从成功母版出发，记录一次有限改款如何经过工艺复核、保存重开、编译、模拟和实物验收。仓库包含空白工艺记录表、虚拟四平工艺单，以及可在普通电脑上运行的合成图案分色实验。

## 从一个改款任务开始

1. 用[需求表](templates/request.md)约定修改部位、尺寸口径、洗整方式和公差。
2. 按[改款工作流](workflow/README.md)在母版副本上修改，用[案例记录](templates/case-record.md)关联每次修改的参数及检查结果。
3. 将软件检查与实物验收分别登记。工厂修改了候选工程时，用[试织反馈表](templates/factory-feedback.md)记录实际上机的修订号。

[恒强适配验证清单](workflow/hengqiang-adapter.md) · [配对案例接收表](templates/paired-case-intake.md) · [针织与计算机视觉文献索引](references/literature.csv)

## 运行合成图案实验

实验用一个 32 × 40 格的三色图案，比较已知调色板最近邻、K-means 和多数滤波在阴影、错位、变形和局部噪声下的表现。所有图像由程序生成。使用 Python 3.9 或更新版本，从仓库根目录运行以下命令。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s experiments/vision_grid -p 'test_*.py' -v
python experiments/vision_grid/run.py --out runs/vision-grid-01
```

Windows PowerShell 可用 `.venv\Scripts\Activate.ps1` 激活环境。每次运行使用新的输出目录，其中包含逐种子指标、汇总 JSON、结果图和调色板索引示例。五种条件、十个种子、三种方法共生成 150 条度量，全部来自同一个图案。

干净输入上，K-means 恢复了全部格点。再做 3 × 3 多数滤波后，总准确率仍为 94.69%，单格细线和孤立点的召回率却降至 8.20%。这说明评估花型保真度时，还要单独统计细小装饰的保留情况。

## 工艺实验

[虚拟四平工艺单](experiments/virtual-rib-swatch.md)记录了 40 针、20 转样块的原生生成、编译和模拟。编译报告未列错误，模拟在同一行标出了 20 个可疑针位，尚无试织结论。[平织段长度修改方案](experiments/001-length-change.md)提供了另一种可与人工基线对照的实验设计。

请将实际项目的填写件、照片、生产工程和现场日志保存在自己的私有工作目录中。
