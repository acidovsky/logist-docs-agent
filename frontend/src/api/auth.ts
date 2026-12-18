import { client } from './client'
import type { Token, User } from './types'

// Данные профиля, которые можно указать при регистрации и правках.
export interface UserProfileInput {
  last_name?: string
  first_name?: string
  middle_name?: string
  position?: string
  phone?: string
}

// Регистрация нового пользователя.
export async function register(
  input: { email: string; password: string } & UserProfileInput,
): Promise<User> {
  const response = await client.post<User>('/auth/register', input)
  return response.data
}

// Вход и получение токена доступа.
export async function login(email: string, password: string): Promise<Token> {
  const response = await client.post<Token>('/auth/login', { email, password })
  return response.data
}

// Данные текущего пользователя.
export async function getCurrentUser(): Promise<User> {
  const response = await client.get<User>('/auth/me')
  return response.data
}

// Изменить свои ФИО, должность и телефон.
export async function updateMyProfile(input: UserProfileInput): Promise<User> {
  const response = await client.patch<User>('/users/me/profile', input)
  return response.data
}
