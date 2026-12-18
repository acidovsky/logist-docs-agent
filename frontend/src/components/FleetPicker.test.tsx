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
})
