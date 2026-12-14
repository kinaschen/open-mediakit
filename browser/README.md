# 浏览器图片模块

原生 ES 模块，无框架、账号或后端依赖。由宿主页面提供上传控件和结果下载；文件只在本机解码与编码。

```js
import { editImage } from './image-editor.mjs'
import { encodeImageDownload } from './image-download.mjs'

const image = await createImageBitmap(file) // file 来自本地 input 或拖放
try {
  const canvas = editImage(image, { rotation: 90, brightness: 5 })
  const { blob, fits } = await encodeImageDownload(
    (mime, quality) => new Promise(resolve => canvas.toBlob(resolve, mime, quality)),
    { mime: 'image/webp', maxBytes: 500 * 1024 },
  )
  // fits=false 表示在允许的质量范围内无法达到目标体积，应提示用户缩小尺寸。
  console.log(blob, fits)
} finally {
  image.close()
}
```

`editImage` 支持 90 度整数倍旋转、水平／垂直翻转、-100 到 100 的亮度／对比度／饱和度调整。输出最长边最多 4096px、像素最多 2400 万。`crop` 是变换后画布上的 `{x,y,width,height}`；`lasso` 是至少三个 `{x,y}` 点，二者互斥。套索结果使用透明背景，建议导出 PNG / WebP。

`image-compression.mjs` 提供尺寸及体积估算；`image-download.mjs` 提供尺寸上限、实际字节上限编码、裁剪几何和安全文件名工具。估算不等于输出保证。PNG 不通过降低质量减少体积；编码器找不到满足上限的结果时返回 `fits=false`。

纯函数测试：`node --test browser/tests/*.test.mjs`。Canvas 渲染需要宿主浏览器支持；此版本未进行跨浏览器视觉验收。

## 桌面工作台交互检查

`e2e/workspace.check.js` 是一个接受 Playwright `page` 与可选配置的异步函数。它覆盖素材／参数／裁剪刷新恢复、编辑与全宽结果视图切换、真实图片和视频处理、下载扩展名、任务进度呈现、后台轮询不抢页面以及模型管理入口。使用隔离的浏览器上下文执行，避免改动日常浏览器草稿。准备测试素材不会下载模型。

可使用独立测试运行器（需要 FFmpeg、可选 Playwright 和 Chromium）：

```bash
# 从 browser 目录安装可选测试依赖；不影响 Python 运行环境。
cd browser
npm install --no-save --package-lock=false playwright
npx playwright install chromium
# 先在另一个终端从仓库根目录启动临时服务：
# uv run --no-sync mediakit serve --data-dir /tmp/open-mediakit-e2e-data
OPEN_MEDIAKIT_E2E_URL=http://127.0.0.1:8000 node e2e/run.mjs
```

测试服务使用未设置令牌的本机监听。运行器生成临时图片和视频并在结束后清理，测试服务器会保留对应任务。纯函数检查仍可单独运行，无需安装 Playwright。

`e2e/preparation.check.js` 检查准备面板、关闭后观察、断连恢复和失败重试；`e2e/settings.check.js` 检查页面导入、校验错误、配置保存和回填。它们拦截安装与导入写请求，不会实际下载模型。工作台下载检查确认真实 HTTP 地址与文件名都含扩展名。

`e2e/product.check.js` 验证取消／继续和刷新恢复、真实字节进度、大视频预览与过期链接恢复、剪辑对比定位、图片共享缩放，以及清理前预览与确认。安装与清理写请求被拦截，不删除真实服务器文件。
