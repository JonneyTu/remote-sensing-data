# remote-sensing-data

USGS Landsat 数据检索与下载脚本。

## 安装依赖

```bash
pip install -r requirements.txt
```

## 使用方式

可通过命令行参数输入：

- 检索范围（`--bbox`）
- 云量阈值（`--max-cloud`）
- 时间范围（`--start-date` / `--end-date`）
- 输入/输出文件夹（`--input-folder` / `--output-folder`）
- 搜索结果最大显示数量（`--search-limit`）
- 下载条数（`--download-count`，不传则交互输入）

```bash
export USGS_USERNAME="your_username"
export USGS_PASSWORD="your_password"

python landsat_usgs_downloader.py \
  --bbox 116.1 39.7 116.8 40.2 \
  --start-date 2023-01-01 \
  --end-date 2023-12-31 \
  --max-cloud 20 \
  --dataset landsat_ot_c2_l2 \
  --input-folder ./input \
  --output-folder ./output \
  --search-limit 30 \
  --download-count 5
```

运行时会先显示搜索结果表格，然后按指定条数下载，并在终端显示每个文件的下载进度条。
