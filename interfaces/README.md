# 恒强制版软件接口

这组接口来自 HQPDS16 x64 固定版本的互操作实验。窗口桥接通过 Windows 标准控件操作已经打开的工艺单。文件工具可以独立运行。菜单编号取自对应版本的菜单资源。

## 工艺单窗口

在 Windows 上把实验用 PDS 复制到工作目录，用恒强打开副本并打开「工艺单」窗口。进入仓库根目录，在 PowerShell 运行以下命令，把目录与进程号替换成本次实验的值。

```powershell
$case = (Resolve-Path .\case).Path
$hq = Get-Process -Id (Read-Host '恒强主进程的 PID')
$target = @('--workspace', $case, '--exe', $hq.Path, '--pid', $hq.Id)
python interfaces/hq_ui/cli.py @target inspect
python interfaces/hq_ui/cli.py @target read-fields
python interfaces/hq_ui/cli.py @target set-field --control-id 3155 --value 40
python interfaces/hq_ui/cli.py @target save-cxc --file (Join-Path $case 'swatch-40.CXC')
```

| 命令 | 检查或改变的对象 | 如何解释结果 |
| --- | --- | --- |
| `inspect` | PID、进程创建时间、可执行文件哈希、当前 PDS 路径、工艺单窗口 | 识别唯一的主窗口及其工艺单对话框 |
| `read-fields` | 直接隶属工艺单的 Edit、ComboBox、Button | 返回控件 ID、文本及可读选择状态 |
| `set-field` | Edit 3155，起始针数 | `field_readback` 表示窗口回读到了请求值 |
| `save-cxc` | 通过按钮 3173 打开原生另存对话框，确认保存 | `file_observed` 表示新文件已出现并已读取文件头、长度及哈希；持久化的业务字段需重开核对 |

窗口类为 `#32770`，桥接依靠直接子按钮 3172、3173、3178 识别工艺单。控制器限定主程序 SHA-256 为 `ea0013d8ebad5e803c88432a0ef65a7c35d7ffde1809830f83cdc2205e4badeb`。目标路径须在工作目录内，另存文件名须为新名称。四平样块的原生生成、编译和模拟结果见[实验记录](../experiments/virtual-rib-swatch.md)。

## 菜单映射

| 菜单项 | 十进制命令 ID |
| --- | ---: |
| 模板 → 标准 | 32913 |
| 文件 → 打开 / 另存为 / 关闭 | 57601 / 57604 / 57602 |
| 编译动作 / 编译信息 / 编译参数 | 42809 / 43260 / 43403 |
| 从绘图进入模拟 / 从 CNT 动作表进入模拟 | 43244 / 42918 |
| 模拟 → 下一个错误 / 下一个警告 | 42921 / 42970 |

同一个 ID 的处理上下文取决于活动文档与窗口。上表可用于界面适配和核对版本。

## 独立编译入口

固定 x64 版本的 `Compile.dll` 导出 `int CP_3(const wchar_t *pdsPath)`。参数是 UTF-16 PDS 路径。以下脚本建立新工作目录、复制输入及存在的同名 CXC/COP、初始化 GDI+ 并加载本机编译器。请从普通 Windows 交互桌面使用独立的 64 位 CPython；厂商的统计窗口出现时需要确认。

```powershell
$install = Split-Path -Parent $hq.Path
python interfaces/compiler/compile_pds.py --install $install --out .\compile-01 .\case\swatch.pds
```

历史 Windows 实验中，初始化 GDI+ 并确认原生窗口后，CP_3 返回 1，样本生成同名 HCD，大小为 34,860 字节。导出函数使用编译器默认参数；配套 COP 如何影响它仍待验证。生成文件还需与主程序编译结果、模拟和试织记录核对。[编译入口代码](compiler/compile_pds.py)

## 离线 CXC 和 PDS

```sh
python interfaces/formats/inspect_file.py sample.CXC
python interfaces/formats/inspect_file.py sample.pds
python -m unittest discover -s interfaces/formats
python -m unittest discover -s interfaces/hq_ui
```

CXC v10 的四字节小端版本号之后是 608 字节头部。相对头部的偏移 0 是起始针数，0x160 至 0x170 的五个 int32 是各组数量。前四组每条 128 字节，第五组每条 32 字节。两个尾部区段的字节数位于头内 0x174、0x18C。解析器要求这些长度与文件末尾精确对齐，保留未知字段，并报告重编码能否逐字节还原输入。行内的具体织法与组织编码仍需逐项标定。[CXC 解析与重建代码](formats/cxc_v10.py)

PDS 读取器支持 CFB v3、512 字节扇区、无 mini-stream 的研究样本。它核对目录、扇区所属和流长度，在流中查找归档的 CXC 标签，报告每条记录的位置与长度。嵌入记录若为 v10，会进一步报告起始针数和分组。零长度标签表示该处没有工艺单载荷。[PDS 与 CXC 检查工具](formats/inspect_file.py)
