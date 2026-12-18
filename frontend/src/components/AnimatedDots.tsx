import { useEffect, useState } from 'react'

// Анимированное многоточие «. .. ...» по кругу — пока идёт ожидание
// (проверка/обновление в Saby). Используется в кнопках в состоянии pending.
// Три точки лежат в фиксированной сетке из трёх колонок: ширина слота
// всегда как у трёх точек, поэтому кнопка не меняет ширину и не дёргается.
export default function AnimatedDots() {
  const [count, setCount] = useState(1)
  useEffect(() => {
    const timer = window.setInterval(() => {
      setCount((prev) => (prev >= 3 ? 1 : prev + 1))
    }, 400)
    return () => window.clearInterval(timer)
  }, [])
  return (
    <span aria-hidden="true" className="inline-grid grid-cols-3">
      {[0, 1, 2].map((index) => (
        <span
          key={index}
          className="text-left"
          style={{ visibility: index < count ? 'visible' : 'hidden' }}
        >
          .
        </span>
      ))}
    </span>
  )
}
