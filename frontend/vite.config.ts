import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

// Настройка сборки и прокси запросов к backend.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Слушаем IPv4, чтобы туннель Tuna мог подключиться к 127.0.0.1.
    host: '127.0.0.1',
    // Разрешаем доступ через внешний туннель Tuna.
    allowedHosts: ['.a.tuna.free'],
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
