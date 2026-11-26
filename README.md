# Knit Workflow · 毛衫制版工作流

从成功母版出发，记录一次有限改款如何经过工艺复核、保存重开、编译、模拟和实物验收。仓库包含真实工艺单和配对实物照、恒强窗口与编译接口、CXC/PDS 文件工具，以及可独立运行的图案分色实验。

## 实验数据和接口

- [菱形挑孔无袖衫工艺单](examples/style-01/process-sheet.png) · [配对实物照](examples/style-01/garment.png) · [可核对的尺寸与针数](examples/style-01/measurements.json)
- [横向花带完整设计单](examples/design-sheet-01/design-sheet.png) · [含四个衣片的结构化长袖工单](examples/reference-order/order.json) · [样本说明](examples/README.md)
- [恒强接口与使用示例](interfaces/README.md) · [工艺单窗口 CLI](interfaces/hq_ui/cli.py) · [原生编译入口](interfaces/compiler/compile_pds.py) · [CXC/PDS 离线读取器](interfaces/formats/inspect_file.py)

## 从一个改款任务开始

1. 用[需求表](templates/request.md)约定修改部位、尺寸口径、洗整方式和公差。
2. 按[改款工作流](workflow/README.md)在母版副本上修改，用[案例记录](templates/case-record.md)关联每次修改的参数及检查结果。
3. 将软件检查与实物验收分别登记。工厂修改了候选工程时，用[试织反馈表](templates/factory-feedback.md)记录实际上机的修订号。

[恒强适配验证清单](workflow/hengqiang-adapter.md) · [配对案例接收表](templates/paired-case-intake.md) · [针织与计算机视觉文献索引](references/literature.csv)

## 运行合成图案实验

实验用一个 32 × 40 格的三色图案，比较已知调色板最近邻、K-means 和多数滤波在阴影、错位、变形和局部噪声下的表现。本节的实验输入由程序生成。[查看分色结果图](examples/vision-grid/contact-sheet.png)。使用 Python 3.9 或更新版本，从仓库根目录运行以下命令。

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
