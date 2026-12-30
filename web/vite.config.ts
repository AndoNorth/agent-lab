import { execFileSync } from 'node:child_process'
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, lazyPlugins } from 'vite-plus'

// One engine version for the repo (python/engine_version.py): SFCT_ENGINE_VERSION if set, else the git tags.
function engineVersion(): string {
  try {
    return execFileSync(
      'python3',
      [path.resolve(import.meta.dirname, '../python/engine_version.py')],
      {
        encoding: 'utf8',
        env: process.env,
      },
    ).trim()
  } catch {
    return 'unknown'
  }
}

export default defineConfig({
  define: { __ENGINE_VERSION__: JSON.stringify(engineVersion()) },
  fmt: { singleQuote: true, semi: false },
  lint: {
    plugins: ['react', 'typescript', 'oxc'],
    rules: {
      'react/rules-of-hooks': 'error',
      'react/only-export-components': [
        'warn',
        {
          allowConstantExport: true,
        },
      ],
      'vite-plus/prefer-vite-plus-imports': 'error',
    },
    options: {
      typeAware: true,
      typeCheck: true,
    },
    jsPlugins: [
      {
        name: 'vite-plus',
        specifier: 'vite-plus/oxlint-plugin',
      },
    ],
  },
  plugins: lazyPlugins(() => [react(), tailwindcss()]),
  resolve: { alias: { '@': path.resolve(import.meta.dirname, 'src') } },
  // SFCT_N8N_PROXY points the dev server at another n8n, for example an isolated copy of the stacks.
  server: { port: 5173, proxy: { '/webhook': process.env.SFCT_N8N_PROXY ?? 'http://localhost' } },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    globals: true,
    css: false,
    testTimeout: 20_000,
  },
})
