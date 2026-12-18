// Подключение matchers jest-dom (toBeInTheDocument и т.п.) для Vitest.
import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// Размонтировать компоненты между тестами (глобалок Vitest нет — чистим сами).
afterEach(() => cleanup())
