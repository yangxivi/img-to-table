# 图转表格 (img-to-table)

把拍摄的 Excel 表格照片转换成可编辑的电子表格。基于百度智能云「表格文字识别 V2」，内置几何校正、表格重建与后处理纠错，支持批量识别和统一导出。

## 功能

- **几何预处理**：自动检测表格四边形并做透视变换，修正翻拍屏幕的倾斜与变形；对表格占比小、下方大片空白的图片做智能兜底。
- **结构化重建**：从百度 `tables_result[].body` 的行列索引重建真正的二维表格，而非按文本行猜测列。
- **列感知纠错**：数字列形近字（O→0）、编码规范化、序号连续性修复、同列高频值一致性修复；低置信度单元格黄色高亮，所有单元格可点击编辑。
- **批量识别**：一次上传多张图片（上限 50 张），逐张处理互不影响；空表格自动切换预处理模式重试。
- **统一导出**：Excel 按「汇总」工作表纵向合并全部数据 + 每个文件独立工作表；也可导出 CSV。
- **准确率校验**：上传标准答案表，按单元格与字符两个维度实测准确率。
- **密钥安全**：密钥仅保存在服务端，通过环境变量或网页设置项配置，不下发浏览器。

## 一键部署

### 方式一：Render（推荐，免费额度）

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/yangxivi/img-to-table)

点击按钮后，在配置页填入你的百度智能云 `BAIDU_API_KEY` 与 `BAIDU_SECRET_KEY` 即可。仓库内 `render.yaml` 已声明全部构建与启动参数。

### 方式二：Railway

[![Deploy on Railway](https://railway.app/button.svg)](https://railway.app/new/template?template=https://github.com/yangxivi/img-to-table)

部署后在 Variables 中添加 `BAIDU_API_KEY`、`BAIDU_SECRET_KEY` 两个环境变量。

### 方式三：Docker（任意自托管服务器）

```bash
docker build -t img-to-table .
docker run -d -p 8000:8000 \
  -e BAIDU_API_KEY=你的APIKey \
  -e BAIDU_SECRET_KEY=你的SecretKey \
  --name img-to-table img-to-table
```

浏览器访问 `http://服务器IP:8000`。

## 本地运行

```bash
# 1. 安装依赖
pip install -r backend/requirements.txt

# 2. 配置密钥（二选一）
#   a. 复制 .env.example 为 .env 并填入密钥
#   b. 启动后在网页右上角「设置」中填写

# 3. 启动
python serve.py
# 或 Windows 双击 start.bat

# 浏览器访问 http://127.0.0.1:3000
```

## 获取百度智能云密钥

1. 登录 [百度智能云控制台](https://console.bce.baidu.com/ai/)
2. 进入「文字识别」→「应用列表」→ 创建应用
3. 复制 API Key 与 Secret Key
4. 确保账户已开通「表格文字识别 V2」能力

## 技术栈

- 后端：Python 3.10+ / FastAPI / OpenCV / Pillow / openpyxl
- 前端：原生 HTML / CSS / JavaScript（无构建依赖）
- OCR：百度智能云表格文字识别 V2 (`/rest/2.0/ocr/v1/table`)

## 准确率说明

界面中的「规则校验通过率」是列类型、序号连续性、同列一致性等后处理规则的校验结果，**不等同于百度 OCR 的像素级准确率**。如需实测准确率，请使用「校验准确率」功能上传标准答案表进行对照。

## 许可证

MIT
