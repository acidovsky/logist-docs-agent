// Подписи полей Saby приходят «слитными» ключами (СсылкаНаPDF,
// УдаленКонтрагентом). Разбиваем их на слова для читаемого отображения:
// «Ссылка на PDF», «Удален контрагентом», при этом аббревиатуры
// (PDF, HTML, ЮЛ, НДС и т.п.) оставляем заглавными.
export function humanizeFieldKey(key: string): string {
  const spaced = key
    .replace(/_/g, ' ')
    // Граница перед заглавной после строчной буквы или цифры:
    // СсылкаНа -> Ссылка На, СсылкаНаHTML -> Ссылка На HTML.
    .replace(/([а-яёa-z0-9])([А-ЯЁA-Z])/g, '$1 $2')
    // Граница перед словом с заглавной после заглавной:
    // ВКабинет -> В Кабинет, PDFFile -> PDF File.
    .replace(/([А-ЯЁA-Z])([А-ЯЁA-Z][а-яёa-z])/g, '$1 $2')
    .trim()
  if (!spaced) return key

  const words = spaced.split(/\s+/)
  return words
    .map((word, index) => {
      if (word.length > 1 && /^[А-ЯЁA-Z0-9]+$/.test(word)) {
        return word.toUpperCase()
      }
      const lower = word.toLowerCase()
      if (index === 0) return lower.charAt(0).toUpperCase() + lower.slice(1)
      return lower
    })
    .join(' ')
}
