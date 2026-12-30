import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AutocompleteInput from './AutocompleteInput'

const suggestionsMock = vi.fn()

vi.mock('../api/autocomplete', () => ({
  getAutocompleteSuggestions: (...args: unknown[]) => suggestionsMock(...args),
}))

describe('AutocompleteInput', () => {
  beforeEach(() => {
    suggestionsMock.mockReset()
    suggestionsMock.mockResolvedValue(['Тент', 'Тентованный'])
  })

  it('показывает подсказки при вводе и выбирает значение мышью', async () => {
    const onChange = vi.fn()
    const onCommit = vi.fn()
    render(
      <AutocompleteInput
        fieldKey="тип_тс"
        value=""
        onChange={onChange}
        onCommit={onCommit}
        label="Тип ТС"
      />,
    )
    const input = screen.getByRole('combobox')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'тен' } })
    expect(onChange).toHaveBeenCalledWith('тен')

    await waitFor(() =>
      expect(suggestionsMock).toHaveBeenCalledWith('тип_тс', 'тен'),
    )
    const option = await screen.findByRole('option', { name: 'Тент' })
    fireEvent.mouseDown(option)
    expect(onCommit).toHaveBeenCalledWith('Тент')
  })

  it('свободный ввод не блокируется и коммитится по blur', () => {
    const onChange = vi.fn()
    const onBlur = vi.fn()
    render(
      <AutocompleteInput
        fieldKey="марка"
        value=""
        onChange={onChange}
        onBlur={onBlur}
        label="Марка"
      />,
    )
    const input = screen.getByRole('combobox')
    fireEvent.change(input, { target: { value: 'Своя марка' } })
    expect(onChange).toHaveBeenCalledWith('Своя марка')
    fireEvent.blur(input)
    expect(onBlur).toHaveBeenCalled()
  })

  it('Enter выбирает подсвеченную подсказку', async () => {
    const onCommit = vi.fn()
    render(
      <AutocompleteInput
        fieldKey="тип_тс"
        value=""
        onChange={vi.fn()}
        onCommit={onCommit}
        label="Тип ТС"
      />,
    )
    const input = screen.getByRole('combobox')
    fireEvent.focus(input)
    await waitFor(() =>
      expect(screen.getAllByRole('option').length).toBe(2),
    )
    fireEvent.keyDown(input, { key: 'ArrowDown' })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(onCommit).toHaveBeenCalledWith('Тент')
  })
})
