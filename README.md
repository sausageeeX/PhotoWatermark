<div align="center">

# PhotoWatermark

给一组照片加上统一署名。拖动预览中的水印，横幅和竖幅会按各自的短边调整大小。

![Windows x64](https://img.shields.io/badge/Windows-x64-236591?style=flat-square)
![Version](https://img.shields.io/badge/version-v2.0-27766b?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-394957?style=flat-square)
![PySide6](https://img.shields.io/badge/UI-PySide6-394957?style=flat-square)
![Pillow](https://img.shields.io/badge/imaging-Pillow-394957?style=flat-square)

**[下载 Windows x64 单文件版](https://github.com/sausageeeX/PhotoWatermark/releases/latest/download/PhotoWatermark-Windows-x64.exe)**　·　[版本说明与 SHA256](https://github.com/sausageeeX/PhotoWatermark/releases/latest)　·　[快速上手](#快速上手)

![真实窗口截图，右侧调整文字署名，左侧实时预览湖面右下角的效果](docs/images/studio.png)

</div>

## 从一张预览到整组导出

- **拖入照片或文件夹**　单张直接编辑，多张自动进入批量处理。点选列表中的不同照片，检查同一组设置在横竖构图中的效果。
- **文字署名**　可搜索 Windows 系统和当前用户安装的字体，选择字形、颜色、字号和不透明度。缺字时会提示并阻止导出。
- **图片水印**　支持透明 PNG 和 JPG，可等比缩放、旋转，并单独记忆不透明度。
- **画布定位**　九宫格快速对齐，也可以直接拖动水印，拖右下角控制点缩放。字号、图片水印最长边和边距都以照片短边为基准。
- **沿用上次设置**　再次打开时恢复水印参数、图片水印路径、目录和导出选项。原照片和批量队列需要重新添加。

## 水印效果

### 文字署名

| 原图 | 右下角署名 · 字号 5% · 边距 5% |
| :--- | :--- |
| ![原始湖景](docs/images/before.jpg) | ![导出后的文字署名](docs/images/text.jpg) |

### 同一个透明 PNG，不同构图

下图使用同一次批量导出的结果。水印最长边设为照片短边的 **24%**，横图的水印约宽 246 像素，竖图约宽 184 像素。点击图片可查看大图。

<p><img width="65%" src="docs/images/landscape.jpg" alt="1536 × 1024 横图，山峰图标水印"><img width="32.5%" src="docs/images/portrait.jpg" alt="768 × 1024 竖图，山峰图标水印"></p>

演示使用 AI 生成的湖景及其竖幅裁切，配合自制山峰图标。水印由 PhotoWatermark 实际导出，展示图已压缩。

## 快速上手

1. 在 64 位 Windows 上下载并双击 **PhotoWatermark-Windows-x64.exe**。无需安装 Python。单文件版启动时会先解包到临时目录。
2. 拖入照片，选择「文字」输入署名，或在「图片」中导入自己的标志。透明背景建议使用 PNG。
3. 先选九宫格位置，再调整边距和不透明度。批量处理时，建议切换到最窄的竖图检查长署名是否放得下。
4. 单张点击「导出照片」。批量请选择输出文件夹，检查文件名后缀，再点「导出全部」。**选中行只切换预览，导出范围是整个列表。**

## 格式与导出

| 项目 | 行为 |
| :--- | :--- |
| 输入 | JPG、JPEG、PNG。含 MPF 多图信息的相机 JPG 读取第一帧主图 |
| 输出 | 沿用原格式或选择 JPEG、PNG。多帧 JPG 加水印后导出为普通单帧图片 |
| JPEG 质量 | 默认尽量沿用原 JPEG 量化表与色度子采样。取消「保留原 JPEG 量化参数」可指定质量 1–100 |
| 文件保护 | 只写新文件，批量默认追加 `_N`。遇到单张失败会继续处理后续照片 |
| 分辨率 | 预览最长边限制为 1800 像素，导出重新读取原图，保持像素尺寸 |

> **分享前检查定位信息。** 程序会尽量保留 EXIF、ICC 和 DPI，包括原照片可能携带的 GPS 坐标。公开发布前请自行检查或清除敏感元数据。

## 开发与构建

面向 Windows x64，建议使用 Windows 10 或 11。源码需要 Python 3.10 及以上，v2.0 使用 64 位 Python 3.12、PySide6 Essentials 6.11.2、Pillow 12.3.0 和 PyInstaller 6.22.3 构建。

### 从源码运行

在仓库根目录打开 PowerShell。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

### 测试与打包

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v

# Windows 目录版与桌面启动检查
.\.venv\Scripts\python.exe -m PyInstaller --clean PhotoWatermark.spec
.\.venv\Scripts\python.exe -B -m tests.verify_bundle
.\.venv\Scripts\python.exe -B -m tests.verify_executable

# Release 单文件版
.\.venv\Scripts\python.exe -m PyInstaller --clean --workpath build-single PhotoWatermark.spec -- --single
.\.venv\Scripts\python.exe -B -m tests.verify_executable --single
```

- 单文件版位于 `dist\PhotoWatermark-Windows-x64.exe`。
- 目录版入口是 `dist\PhotoWatermark\PhotoWatermark.exe`，分发时需保留整个文件夹及其中的 `_internal`。
- 重新构建前请先备份已有输出。桌面检查需要可交互的 Windows 会话。

### 项目结构

```text
main.py                    启动入口
photowatermark/
  app.py · theme.py        主窗口与界面样式
  fonts.py · font_picker.py  字体发现、搜索与缺字检查
  preview.py · watermark.py  画布交互、定位与合成
  photo_io.py              照片读写与元数据
  batch.py · workers.py    批量队列与后台任务
  preferences.py · settings_values.py  参数存储与校验
tests/                     单元测试、桌面验收与打包检查
docs/images/               窗口截图与导出示例
requirements*.txt          运行与构建依赖
PhotoWatermark.spec        两种 Windows 构建共用的配置
```

## 常见问题

**为什么选不到 WebP、TIFF 或 RAW？** 当前只支持 JPG、JPEG 和 PNG。请先从修图软件导出支持的格式。

**为什么无法导出？** 检查署名是否为空、字体是否缺字、图片水印是否丢失或完全透明，以及不透明度是否为零。新安装字体后请重启程序。

**预览和导出会逐像素相同吗？** 两者按同一套定位规则处理 EXIF 方向和水印比例。预览缩放、字体栅格化和 JPEG 重新编码可能造成细节差异。沿用 JPEG 量化表也会重新编码。

**如何清除上次使用记录？** 选择「恢复默认设置」会重置参数、记忆目录和最近水印记录，保留当前队列和磁盘文件。程序通过 QSettings 在当前 Windows 用户下保存设置，源码版与 EXE 共用。
