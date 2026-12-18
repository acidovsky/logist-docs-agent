import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { AssignableUser } from '../api/types'
import UserCombobox, {
  profileCompleteness,
  sortAssignableUsers,
  userOptionLabel,
} from './UserCombobox'

function user(partial: Partial<AssignableUser>): AssignableUser {
  return {
    id: 1,
    email: 'a@test.local',
    last_name: '',
    first_name: '',
    middle_name: '',
    position: '',
    ...partial,
  }
}

const realUser = user({
  id: 2,
  email: 'gss@tkdon.ru',
  last_name: 'Герц',
  first_name: 'С.',
  middle_name: 'С.',
})
const testUser = user({ id: 3, email: 'ivan@test.local', last_name: 'Иванов' })
const emptyUser = user({ id: 4, email: 'empty@test.local' })

describe('UserCombobox helpers', () => {
  it('полностью заполненные профили идут раньше тестовых', () => {
    expect(profileCompleteness(realUser)).toBe(3)
    expect(profileCompleteness(testUser)).toBe(1)
    const sorted = sortAssignableUsers([emptyUser, testUser, realUser])
    expect(sorted.map((u) => u.id)).toEqual([2, 3, 4])
  })

  it('подпись пользователя — фамилия с инициалами и email', () => {
    expect(userOptionLabel(realUser)).toBe('Герц С. С. · gss@tkdon.ru')
    expect(userOptionLabel(testUser)).toBe('Иванов · ivan@test.local')
    expect(userOptionLabel(emptyUser)).toBe('empty@test.local')
  })
})

describe('UserCombobox', () => {
  it('фильтрует список по введённому тексту и выбирает пользователя', () => {
    const onChange = vi.fn()
    render(
      <UserCombobox
        users={[testUser, realUser]}
        value={null}
        onChange={onChange}
      />,
    )
    const input = screen.getByRole('combobox')
    fireEvent.focus(input)
    fireEvent.change(input, { target: { value: 'герц' } })

    expect(screen.queryByText(/Иванов/)).not.toBeInTheDocument()
    fireEvent.mouseDown(screen.getByRole('option', { name: /Герц/ }))
    expect(onChange).toHaveBeenCalledWith(2)
  })

  it('показывает выбранного пользователя с именем, а не только email', () => {
    render(
      <UserCombobox
        users={[realUser]}
        value={2}
        onChange={vi.fn()}
      />,
    )
    expect(screen.getByRole('combobox')).toHaveValue('Герц С. С. · gss@tkdon.ru')
  })
})
