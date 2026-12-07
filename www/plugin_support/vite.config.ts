import {resolve} from 'path';
import {defineConfig} from 'vite';
import dts from 'vite-plugin-dts';
import checker from 'vite-plugin-checker';

const outDir = 'dist';

export default defineConfig({
  plugins: [
    dts(),
    checker({typescript: true, eslint: {lintCommand: 'eslint', useFlatConfig: true}}),
  ],
  build: {
    lib: {
      entry: resolve(import.meta.dirname, 'src/index.ts'),
      name: 'buildbot-plugin-support',
      fileName: 'buildbot-plugin-support',
    },
    // keep in sync with base/public/browser-warning-list.js
    target: ['es2022'],
    outDir: outDir,
    emptyOutDir: true,
  },
});
