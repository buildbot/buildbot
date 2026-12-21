import {resolve} from 'path';
import {defineConfig} from 'vite';
import checker from 'vite-plugin-checker';
import react from '@vitejs/plugin-react';
import dts from 'vite-plugin-dts';
import {viteStaticCopy} from 'vite-plugin-static-copy';

const outDir = 'dist';

export default defineConfig({
  plugins: [
    react(),
    checker({typescript: true, eslint: {lintCommand: 'eslint', useFlatConfig: true}}),
    dts(),
    viteStaticCopy({
      targets: [{src: './src/styles/colors.scss', dest: '', rename: {stripBase: true}}],
    }),
  ],
  build: {
    lib: {
      entry: resolve(import.meta.dirname, 'src/main.ts'),
      formats: ['es'],
      name: 'buildbotUi',
      fileName: 'buildbot-ui',
      cssFileName: 'style',
    },
    rolldownOptions: {
      external: [
        'axios',
        'buildbot-data-js',
        'mobx',
        'mobx-react',
        'moment',
        'react',
        'react/jsx-runtime',
        'react-dom',
        'react-router-dom',
      ],
      output: {
        globals: {
          axios: 'axios',
          'buildbot-data-js': 'BuildbotDataJs',
          mobx: 'mobx',
          'mobx-react': 'mobxReact',
          react: 'React',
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
        quietDeps: true,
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
  define: {
    'process.env.NODE_ENV': '"production"',
  },
});
