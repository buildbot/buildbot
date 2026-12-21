import {resolve} from 'path';
import {defineConfig} from 'vite';
import checker from 'vite-plugin-checker';
import react from '@vitejs/plugin-react';

const outDir = 'buildbot_waterfall_view/static';

export default defineConfig({
  plugins: [
    react(),
    checker({typescript: true, eslint: {lintCommand: 'eslint', useFlatConfig: true}}),
  ],
  define: {
    'process.env.NODE_ENV': '"production"',
  },
  build: {
    lib: {
      entry: resolve(import.meta.dirname, 'src/index.ts'),
      name: 'buildbotConsoleViewPlugin',
      formats: ['umd'],
      fileName: 'scripts',
    },
    rolldownOptions: {
      external: [
        'axios',
        'buildbot-data-js',
        'buildbot-plugin-support',
        'buildbot-ui',
        'mobx',
        'mobx-react',
        'moment',
        'react',
        'react/jsx-runtime',
        'react-dom',
        'react-router-dom',
      ],
      output: {
        assetFileNames: 'styles.css',
        entryFileNames: 'scripts.js',
        globals: {
          axios: 'axios',
          'buildbot-data-js': 'BuildbotDataJs',
          'buildbot-plugin-support': 'BuildbotPluginSupport',
          'buildbot-ui': 'BuildbotUi',
          mobx: 'mobx',
          'mobx-react': 'mobxReact',
          react: 'React',
          'react/jsx-runtime': 'ReactJSXRuntime',
          moment: 'moment',
          'react-dom': 'ReactDOM',
          'react-router-dom': 'ReactRouterDOM',
        },
      },
    },
    // keep in sync with base/public/browser-warning-list.js
    target: ['es2022'],
    outDir: outDir,
    emptyOutDir: true,
  },
  css: {
    preprocessorOptions: {
      scss: {
        api: 'modern-compiler',
      },
    },
  },
  test: {
    environment: 'jsdom',
    // required to fake nextTick: https://vitest.dev/guide/migration.html#timer-mocks-3925
    pool: 'threads',
    maxWorkers: 1,
    isolate: false,
  },
});
