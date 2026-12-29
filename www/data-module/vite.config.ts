import {resolve} from 'path';
import {defineConfig} from 'vite';
import checker from 'vite-plugin-checker';
import react from '@vitejs/plugin-react';
import dts from 'vite-plugin-dts';

const outDir = 'dist';

export default defineConfig({
  plugins: [
    react(),
    dts(),
    checker({typescript: true, eslint: {lintCommand: 'eslint', useFlatConfig: true}}),
  ],
  build: {
    lib: {
      entry: resolve(import.meta.dirname, 'src/main.ts'),
      formats: ['es'],
      name: 'buildbot-data-js',
      fileName: 'buildbot-data-js',
    },
    rolldownOptions: {
      external: ['axios', 'mobx', 'react', 'moment'],
      output: {
        globals: {
          axios: 'axios',
          mobx: 'mobx',
          react: 'React',
          moment: 'moment',
        },
      },
    },
    // keep in sync with base/public/browser-warning-list.js
    target: ['es2022'],
    outDir: outDir,
    emptyOutDir: true,
    minify: false,
  },
  test: {
    environment: 'jsdom',
    // required to fake nextTick: https://vitest.dev/guide/migration.html#timer-mocks-3925
    pool: 'threads',
    maxWorkers: 1,
    isolate: false,
  },
});
