import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import federation from '@originjs/vite-plugin-federation'

export default defineConfig({
  plugins: [
    vue(),
    federation({
      name: 'RssSubscribeRules',
      filename: 'remoteEntry.js',
      exposes: { './Page': './src/Page.vue', './Config': './src/Config.vue' },
      shared: { vue: { requiredVersion: false, generate: false, singleton: true } },
    }),
  ],
  build: {
    outDir: '../dist', emptyOutDir: true, target: 'esnext', minify: false,
    rollupOptions: { input: {} },
  },
})
