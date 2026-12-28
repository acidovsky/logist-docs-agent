import { describe, expect, it } from 'vitest'
import type { TransportDocumentItem } from '../api/transport'
import {
  documentSabyLink,
  documentSabyState,
  documentStatusLabel,
  documentStatusTone,
  isDraftDocument,
} from './TransportDocumentsPanel'

function doc(partial: Partial<TransportDocumentItem>): TransportDocumentItem {
  return {
    id: 1,
    deal_id: 1,
    doc_type: 'ETRN',
    status: 'created',
    route_point_id: null,
    number: '',
    saby_doc_id: null,
    carrier_driver_row_id: null,
    carrier_name: '',
    carrier_phone: '',
    saby_qr_url: '',
    payload: {},
    created_at: '2026-12-26T10:00:00',
    updated_at: '2026-12-26T10:00:00',
    ...partial,
  }
}

describe('статус транспортного документа по Saby', () => {
  it('черновик Saby показывается как «Черновик» независимо от локального статуса', () => {
    const item = doc({
      status: 'sent_to_saby',
      saby_doc_id: 'saby-1',
      saby_state: 'Документ редактируется',
    })
    expect(documentSabyState(item)).toBe('Документ редактируется')
    expect(documentStatusLabel(item)).toBe('Черновик')
    expect(documentStatusTone(item)).toBe('hot')
  })

  it('состояние из payload используется, если поле saby_state не пришло', () => {
    const item = doc({
      status: 'created',
      saby_doc_id: 'saby-2',
      payload: { saby: { state: 'В обработке' } },
    })
    expect(documentStatusLabel(item)).toBe('В обработке')
    expect(documentStatusTone(item)).toBe('progress')
  })

  it('локальный документ без Saby ID — «Черновик (не отправлен)»', () => {
    const item = doc({ status: 'created' })
    expect(documentStatusLabel(item)).toBe('Черновик (не отправлен)')
    expect(documentStatusTone(item)).toBe('neutral')
  })

  it('финальное состояние Saby и скорректированный документ', () => {
    expect(
      documentStatusLabel(
        doc({ saby_state: 'Выполнение завершено успешно', saby_doc_id: 's' }),
      ),
    ).toBe('Завершено успешно')
    expect(documentStatusTone(doc({ status: 'corrected' }))).toBe('warm')
  })

  it('черновиком считается состояние Saby или локальный созданный документ', () => {
    expect(
      isDraftDocument(
        doc({ status: 'sent_to_saby', saby_state: 'Документ редактируется' }),
      ),
    ).toBe(true)
    expect(
      isDraftDocument(doc({ status: 'sent_to_saby', saby_state: 'В обработке' })),
    ).toBe(false)
    expect(isDraftDocument(doc({ status: 'created' }))).toBe(true)
    expect(
      isDraftDocument(doc({ status: 'sent_to_saby', saby_doc_id: 'old' })),
    ).toBe(true)
    expect(isDraftDocument(doc({ status: 'corrected' }))).toBe(false)
  })

  it('ссылка на документ в Saby берётся из payload или по Saby ID', () => {
    expect(
      documentSabyLink(
        doc({
          payload: { saby_draft: { link: 'https://online.sbis.ru/doc/1' } },
        }),
      ),
    ).toBe('https://online.sbis.ru/doc/1')
    expect(
      documentSabyLink(
        doc({
          saby_doc_id: 'saby-1',
          payload: { saby: { link: 'https://online.sbis.ru/doc/2' } },
        }),
      ),
    ).toBe('https://online.sbis.ru/doc/2')
    expect(documentSabyLink(doc({ saby_doc_id: 'saby id' }))).toBe(
      'https://online.sbis.ru/opendoc.html?guid=saby%20id',
    )
    expect(documentSabyLink(doc({}))).toBe('')
  })
})
