// https://nuxt.com/docs/api/configuration/nuxt-config
import tailwindcss from '@tailwindcss/vite'

const frontendHost = String(process.env.NUXT_HOST || '').trim()
const frontendPort = Number.parseInt(String(process.env.NUXT_PORT || process.env.PORT || '3000').trim(), 10)
const backendPort = String(process.env.WECHAT_TOOL_PORT || '10392').trim() || '10392'
const devProxyTarget = `http://127.0.0.1:${backendPort}/api`
const customBuildDir = String(process.env.NUXT_BUILD_DIR || '').trim()
const customOutputDir = String(process.env.NUXT_OUTPUT_DIR || '').trim()

// Modern Chromium/Electron and browsers all support WOFF2; omit duplicate FontAwesome TTF fallbacks.
const stripFontAwesomeTtfPlugin = {
  name: 'strip-fontawesome-ttf',
  enforce: 'pre' as const,
  transform(code: string, id: string) {
    const normalized = id.split('?')[0].replace(/\\/g, '/')
    if (!normalized.includes('/@fortawesome/fontawesome-free/css/') || !normalized.endsWith('.css')) {
      return null
    }
    const stripped = code.replace(/,\s*url\([^)]*\.ttf(?:[?#][^)]*)?\)\s*format\(["']truetype["']\)/gi, '')
    return stripped === code ? null : { code: stripped, map: null }
  },
}

export default defineNuxtConfig({
  ...(customBuildDir ? { buildDir: customBuildDir } : {}),
  compatibilityDate: '2025-07-15',
  devtools: { enabled: false },
  experimental: {
    // This app does not use Nuxt route rules on the client, so disabling
    // the app manifest avoids an unnecessary `/_nuxt/builds/meta/dev.json`
    // preload request and the related Chrome warning in dev mode.
    appManifest: false,
  },

  runtimeConfig: {
    public: {
      // Full API base, including `/api` when needed.
      // Example: `NUXT_PUBLIC_API_BASE=http://127.0.0.1:10392/api`
      apiBase: process.env.NUXT_PUBLIC_API_BASE || '/api',
    },
  },
  
  // 配置前端开发服务器端口
  devServer: {
    ...(frontendHost ? { host: frontendHost } : {}),
    port: Number.isInteger(frontendPort) && frontendPort >= 1 && frontendPort <= 65535 ? frontendPort : 3000
  },
  
  // 配置API代理，解决跨域问题
  nitro: {
    ...(customOutputDir ? { output: { dir: customOutputDir } } : {}),
    devProxy: {
      '/api': {
        // `h3` strips the matched prefix (`/api`) before calling the middleware,
        // so the proxy target must include `/api` to preserve backend routes.
        target: devProxyTarget,
        changeOrigin: true
      }
    }
  },
  
  vite: {
    plugins: [stripFontAwesomeTtfPlugin, tailwindcss()],
    optimizeDeps: {
      include: [
        'three',
        'three/addons/objects/Reflector.js',
        'three/addons/postprocessing/EffectComposer.js',
        'three/addons/postprocessing/OutputPass.js',
        'three/addons/postprocessing/RenderPass.js',
        'three/addons/postprocessing/UnrealBloomPass.js',
        'markdown-it',
        'vue-stick-to-bottom',
        '@vueuse/core',
        'clsx',
        'tailwind-merge',
      ],
    },
    server: {
      warmup: {
        clientFiles: [
          './components/SettingsDialog.vue',
          './pages/chat/[[username]].vue',
          './pages/contacts.vue',
          './components/search/GlobalSearchDialog.vue',
        ],
      },
    },
  },

  // 应用配置
  css: [
    '~/assets/css/tailwind.css',
    '@fortawesome/fontawesome-free/css/all.min.css',
    '~/assets/css/chat.css',
    '~/assets/css/record-pages.css',
    '~/assets/css/export-panels.css'
  ],

  // 应用配置
  app: {
    head: {
      title: 'xwechat',
      meta: [
        { charset: 'utf-8' },
        { name: 'viewport', content: 'width=device-width, initial-scale=1' },
        { name: 'description', content: 'xwechat - 个人微信数据分析与互动工具' }
      ],
      link: [
        { rel: 'icon', type: 'image/png', href: '/logo.png' }
      ]
    }
  },
  
  // 模块配置
  modules: [
    '@pinia/nuxt'
  ],

  // 启用组件自动导入
  components: [
    { path: '~/components', pathPrefix: false,
      ignore: ['ai-elements/**'] }
  ],
  
})
