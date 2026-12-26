import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { FleetVehicle } from '../api/deals'
import FleetPicker from './FleetPicker'

function vehicle(partial: Partial<FleetVehicle>): FleetVehicle {
  return {
    plate: 'А100АА 77',
    brand: 'ГАЗель',
    vin: 'TESTVIN0000000001',
    type: 'Фургон',
    label: 'А100АА 77 · ГАЗель',
    example: false,
    in_deal: false,
    row_id: '',
    values: { госномер: 'А100АА 77' },
    meets_requirement: false,
    requirement_warning: '',
    ...partial,
  }
}

describe('FleetPicker', () => {
  it('клик по обычной машине вызывает выбор', () => {
    const onSelect = vi.fn()
    render(<FleetPicker vehicles={[vehicle({})]} onSelect={onSelect} />)
    fireEvent.click(screen.getByRole('button', { name: /А100АА/ }))
    expect(onSelect).toHaveBeenCalledTimes(1)
  })

  it('выбранная машина полупрозрачная, крестик снимает выбор', () => {
    const onSelect = vi.fn()
    const onRemove = vi.fn()
    render(
      <FleetPicker
        vehicles={[vehicle({})]}
        onSelect={onSelect}
        onRemove={onRemove}
        selectedKey="А100АА 77"
      />,
    )
    const chip = screen.getByRole('button', { name: /^А100АА/ })
    expect(chip).toHaveAttribute('aria-pressed', 'true')
    expect(chip.className).toContain('opacity-70')

    fireEvent.click(
      screen.getByRole('button', { name: /Убрать машину/ }),
    )
    expect(onRemove).toHaveBeenCalledTimes(1)
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('машина уже в заказе недоступна повторно, но убирается крестиком', () => {
    const onSelect = vi.fn()
    const onRemove = vi.fn()
    render(
      <FleetPicker
        vehicles={[vehicle({ in_deal: true, row_id: 'row-1' })]}
        onSelect={onSelect}
        onRemove={onRemove}
      />,
    )
    expect(screen.getByRole('button', { name: /^А100АА/ })).toBeDisabled()
    expect(screen.getByText(/уже в заказе/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Убрать машину/ }))
    expect(onRemove).toHaveBeenCalledTimes(1)
    expect(onSelect).not.toHaveBeenCalled()
  })

  it('для примеров показывает пометку «пример»', () => {
    render(
      <FleetPicker
        vehicles={[vehicle({ example: true })]}
        onSelect={vi.fn()}
      />,
    )
    expect(screen.getByText('пример')).toBeInTheDocument()
  })

  it('показывает сначала подходящие, затем неподходящие и неполные по отдельному клику', () => {
    const vehicles: FleetVehicle[] = [
      vehicle({
        plate: 'У111УУ 77',
        label: 'У111УУ 77 · Тент',
        requirement_warning: 'Нужен тент',
      }),
      vehicle({ plate: '', vin: '', brand: '', label: '' }),
      vehicle({ plate: 'А100АА 77', label: 'А100АА 77 · ГАЗель', meets_requirement: true }),
      vehicle({ plate: '', vin: '', brand: '', label: '' }),
      vehicle({
        plate: 'У222УУ 77',
        label: 'У222УУ 77 · Бортовой',
        requirement_warning: 'Нужен тент',
      }),
    ]
    render(<FleetPicker vehicles={vehicles} onSelect={vi.fn()} />)

    expect(screen.getByRole('button', { name: /А100АА/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /У111УУ/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /У222УУ/ })).not.toBeInTheDocument()
    expect(screen.queryAllByRole('button', { name: /Машина без названия/ })).toHaveLength(0)

    const unsuitableToggle = screen.getByRole('button', { name: /Неподходящие: 2/ })
    const incompleteToggle = screen.getByRole('button', { name: /Неполные: 2/ })
    expect(unsuitableToggle).toHaveAttribute('aria-expanded', 'false')
    expect(incompleteToggle).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(unsuitableToggle)
    const firstUnsuitable = screen.getByRole('button', { name: /У111УУ/ })
    const secondUnsuitable = screen.getByRole('button', { name: /У222УУ/ })
    const suitableCard = screen.getByRole('button', { name: /А100АА/ })
    expect(suitableCard.compareDocumentPosition(firstUnsuitable) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryAllByRole('button', { name: /Машина без названия/ })).toHaveLength(0)
    expect(incompleteToggle).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(incompleteToggle)
    const incompleteCards = screen.getAllByRole('button', { name: /Машина без названия/ })
    expect(incompleteCards).toHaveLength(2)
    expect(secondUnsuitable.compareDocumentPosition(incompleteCards[0]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    fireEvent.click(unsuitableToggle)
    expect(screen.queryByRole('button', { name: /У111УУ/ })).not.toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: /Машина без названия/ })).toHaveLength(2)
  })

  it('неподходящие помечаются короткими минусами без бейджа «не соответствует»', () => {
    const onSelect = vi.fn()
    render(
      <FleetPicker
        vehicles={[
          vehicle({ requirement_warning: 'тип кузова\nгрузоподъёмность' }),
        ]}
        onSelect={onSelect}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: /Неподходящие: 1/ }))

    expect(screen.getByText('− тип кузова').className).toContain('text-xs')
    expect(screen.getByText('− грузоподъёмность')).toBeInTheDocument()
    expect(screen.queryByText(/не соответствует требованию/)).not.toBeInTheDocument()
  })
})
