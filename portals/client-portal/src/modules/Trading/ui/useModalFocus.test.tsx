import { useRef, useState, type ReactNode } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useModalFocus } from './useModalFocus'

function Harness({
  children,
  onRequestClose,
  unmountTrigger = false,
  withTrigger = true,
  focusableContainer = false,
}: {
  children: ReactNode
  onRequestClose: () => void
  unmountTrigger?: boolean
  withTrigger?: boolean
  focusableContainer?: boolean
}) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const { onBackdropMouseDown } = useModalFocus({
    open,
    containerRef,
    returnFocusRef: triggerRef,
    onRequestClose: () => {
      onRequestClose()
      setOpen(false)
    },
  })
  return (
    <>
      {withTrigger && !(unmountTrigger && open) && (
        <button ref={triggerRef} type="button" onClick={() => setOpen(true)}>
          Открыть
        </button>
      )}
      {open && (
        <div data-testid="backdrop" onMouseDown={onBackdropMouseDown}>
          <div ref={containerRef} role="dialog" aria-label="Окно" tabIndex={focusableContainer ? -1 : undefined}>
            {children}
          </div>
        </div>
      )}
    </>
  )
}
const openWindow = async () => {
  await userEvent.click(screen.getByRole('button', { name: 'Открыть' }))
  return screen.getByRole('dialog', { name: 'Окно' })
}
afterEach(() => {
  document.body.style.overflow = ''
})

describe('useModalFocus', () => {
  test('changes nothing while closed', () => {
    document.body.style.overflow = 'scroll'
    render(
      <Harness onRequestClose={vi.fn()}>
        <input aria-label="Поле" />
      </Harness>,
    )
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(document.body.style.overflow).toBe('scroll')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  test('locks page scroll while open and puts back what was there before', async () => {
    document.body.style.overflow = 'scroll'
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    await openWindow()
    expect(document.body.style.overflow).toBe('hidden')
    await userEvent.keyboard('{Escape}')
    expect(document.body.style.overflow).toBe('scroll')
  })

  test('focuses the first enabled field before any button', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Закрыть</button>
        <input type="hidden" />
        <textarea disabled aria-label="Выключено" />
        <select aria-label="Список">
          <option>1</option>
        </select>
        <input aria-label="Поле" />
      </Harness>,
    )
    await openWindow()
    await waitFor(() => expect(screen.getByRole('combobox', { name: 'Список' })).toHaveFocus())
  })

  test('falls back to the first enabled button and leaves focus alone when nothing can take it', async () => {
    const view = render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button" disabled>
          Выключена
        </button>
        <button type="button">Первая</button>
        <button type="button">Вторая</button>
      </Harness>,
    )
    await openWindow()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Первая' })).toHaveFocus())
    view.unmount()
    render(
      <Harness onRequestClose={vi.fn()}>
        <p>Только текст</p>
      </Harness>,
    )
    const trigger = screen.getByRole('button', { name: 'Открыть' })
    await userEvent.click(trigger)
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
    expect(trigger).toHaveFocus()
  })

  test('does not move focus that is already inside the window', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <input aria-label="Первое" />
        <input aria-label="Второе" autoFocus />
      </Harness>,
    )
    await openWindow()
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
    expect(screen.getByLabelText('Второе')).toHaveFocus()
  })

  test('Tab wraps from the last control to the first and Shift+Tab from the first to the last', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Первая</button>
        <input type="hidden" />
        <input aria-label="Поле" />
        <button type="button" disabled>
          Выключена
        </button>
        <button type="button">Последняя</button>
      </Harness>,
    )
    await openWindow()
    const first = screen.getByRole('button', { name: 'Первая' })
    const last = screen.getByRole('button', { name: 'Последняя' })
    last.focus()
    await userEvent.tab()
    expect(first).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(last).toHaveFocus()
    await userEvent.tab({ shift: true })
    expect(screen.getByLabelText('Поле')).toHaveFocus()
  })

  test('focus outside the window is pulled in by Tab (first control) and Shift+Tab (last control)', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Первая</button>
        <button type="button">Последняя</button>
      </Harness>,
    )
    await openWindow()
    // The window takes its first focus in a frame of its own. Moving focus out before that frame has run would let it
    // fire in the middle of the Tab below and pull focus in once more, which is not what this test is about.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Первая' })).toHaveFocus())
    const outside = document.createElement('button')
    document.body.append(outside)
    outside.focus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Первая' })).toHaveFocus()
    outside.focus()
    await userEvent.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Последняя' })).toHaveFocus()
    outside.remove()
  })

  test('Tab does nothing in a window without controls and keeps focus where it is', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <p>Только текст</p>
      </Harness>,
    )
    await openWindow()
    const event = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
    window.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(true)
  })

  test('Tab inside the window between controls is left to the browser', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Первая</button>
        <button type="button">Вторая</button>
        <button type="button">Третья</button>
      </Harness>,
    )
    await openWindow()
    screen.getByRole('button', { name: 'Вторая' }).focus()
    const event = new KeyboardEvent('keydown', { key: 'Tab', cancelable: true })
    window.dispatchEvent(event)
    expect(event.defaultPrevented).toBe(false)
  })

  test('Escape calls the close handler, other keys do not', async () => {
    const close = vi.fn()
    render(
      <Harness onRequestClose={close}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    await openWindow()
    await userEvent.keyboard('a')
    await userEvent.keyboard('{Enter}')
    expect(close).not.toHaveBeenCalled()
    await userEvent.keyboard('{Escape}')
    expect(close).toHaveBeenCalledTimes(1)
  })

  test('the backdrop asks to close only when it is the target of the press', async () => {
    const close = vi.fn()
    render(
      <Harness onRequestClose={close}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    const dialog = await openWindow()
    fireEvent.mouseDown(dialog)
    fireEvent.mouseDown(screen.getByRole('button', { name: 'Кнопка' }))
    expect(close).not.toHaveBeenCalled()
    fireEvent.mouseDown(screen.getByTestId('backdrop'))
    expect(close).toHaveBeenCalledTimes(1)
  })

  test('a press on the backdrop that closes the window keeps the browser from moving focus to the page body', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    const dialog = await openWindow()
    expect(fireEvent.mouseDown(screen.getByRole('button', { name: 'Кнопка' }))).toBe(true)
    expect(fireEvent.mouseDown(dialog)).toBe(true)
    expect(fireEvent.mouseDown(screen.getByTestId('backdrop'))).toBe(false)
  })

  test('after a press on the backdrop the focus is on the trigger', async () => {
    render(
      <Harness onRequestClose={vi.fn()}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    await openWindow()
    await userEvent.pointer({ keys: '[MouseLeft]', target: screen.getByTestId('backdrop') })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Открыть' })).toHaveFocus()
  })

  test('a press on the backdrop scrollbar (outside its client area) does not ask to close', async () => {
    const close = vi.fn()
    render(
      <Harness onRequestClose={close}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    await openWindow()
    const backdrop = screen.getByTestId('backdrop')
    Object.defineProperty(backdrop, 'clientWidth', { configurable: true, value: 985 })
    Object.defineProperty(backdrop, 'clientHeight', { configurable: true, value: 700 })
    backdrop.getBoundingClientRect = () => ({
      left: 0,
      top: 0,
      right: 1000,
      bottom: 700,
      width: 1000,
      height: 700,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    })
    fireEvent.mouseDown(backdrop, { clientX: 995, clientY: 300 })
    expect(close).not.toHaveBeenCalled()
    fireEvent.mouseDown(backdrop, { clientX: 500, clientY: 300 })
    expect(close).toHaveBeenCalledTimes(1)
  })

  test('a window whose content cannot take focus yet is focused itself', async () => {
    render(
      <Harness onRequestClose={() => undefined} focusableContainer>
        <p>Загружаем…</p>
      </Harness>,
    )
    const dialog = await openWindow()
    await waitFor(() => expect(dialog).toHaveFocus())
  })

  test('focus that the browser drops when loaded content replaces the focused element goes to the first field', async () => {
    let finishLoading = () => {}
    function Loading() {
      const [loaded, setLoaded] = useState(false)
      finishLoading = () => setLoaded(true)
      return loaded ? <input aria-label="Поле" /> : <button type="button">Загружаем…</button>
    }
    render(
      <Harness onRequestClose={() => undefined} focusableContainer>
        <Loading />
      </Harness>,
    )
    const dialog = await openWindow()
    const placeholder = await screen.findByRole('button', { name: 'Загружаем…' })
    await waitFor(() => expect(placeholder).toHaveFocus())
    // The content loads by itself: no key, pointer press or click inside the window.
    act(() => finishLoading())
    await waitFor(() => expect(screen.getByRole('textbox', { name: 'Поле' })).toHaveFocus())
    expect(dialog).not.toHaveFocus()
  })

  test('a click alone (screen reader, voice control) counts as using the window: dropped focus goes to the window', async () => {
    function Form() {
      const [sent, setSent] = useState(false)
      return (
        <>
          <input aria-label="Поле" />
          {!sent && (
            <button type="button" onClick={() => setSent(true)}>
              Отправить
            </button>
          )}
        </>
      )
    }
    render(
      <Harness onRequestClose={() => undefined} focusableContainer>
        <Form />
      </Harness>,
    )
    const dialog = await openWindow()
    await waitFor(() => expect(screen.getByLabelText('Поле')).toHaveFocus())
    screen.getByLabelText('Поле').blur()
    fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
    await waitFor(() => expect(dialog).toHaveFocus())
    expect(screen.getByLabelText('Поле')).not.toHaveFocus()
  })

  test('focus that falls to the page body after a change in the window goes to the window itself, without scrolling', async () => {
    function Form() {
      const [failed, setFailed] = useState(false)
      return (
        <>
          <button type="button">Закрыть форму</button>
          <input aria-label="Поле" />
          <button type="button" onClick={() => setFailed(true)}>
            Отправить
          </button>
          {failed && <p role="alert">Не удалось отправить</p>}
        </>
      )
    }
    render(
      <Harness onRequestClose={() => undefined} focusableContainer>
        <Form />
      </Harness>,
    )
    const dialog = await openWindow()
    await waitFor(() => expect(screen.getByLabelText('Поле')).toHaveFocus())
    const focus = vi.spyOn(HTMLElement.prototype, 'focus')
    try {
      // The pressed button was disabled while the request ran, so the browser had dropped focus to the body.
      screen.getByLabelText('Поле').blur()
      expect(document.body).toHaveFocus()
      fireEvent.pointerDown(screen.getByRole('button', { name: 'Отправить' }))
      fireEvent.click(screen.getByRole('button', { name: 'Отправить' }))
      await screen.findByRole('alert')
      await waitFor(() => expect(dialog).toHaveFocus())
      expect(screen.getByRole('button', { name: 'Закрыть форму' })).not.toHaveFocus()
      const onDialog = focus.mock.contexts.map((context, index) => [context, focus.mock.calls[index]] as const)
      expect(onDialog.filter(([context]) => context === dialog)).toEqual([[dialog, [{ preventScroll: true }]]])
    } finally {
      focus.mockRestore()
    }
  })

  test('after a key press, focus dropped to the page body goes to the window, and Tab keys from there stay inside', async () => {
    function Form() {
      const [sent, setSent] = useState(false)
      return (
        <>
          <button type="button">Первая</button>
          {!sent && (
            <button type="button" onClick={() => setSent(true)}>
              Отправить
            </button>
          )}
          <button type="button">Последняя</button>
        </>
      )
    }
    render(
      <Harness onRequestClose={() => undefined} focusableContainer>
        <Form />
      </Harness>,
    )
    const dialog = await openWindow()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Первая' })).toHaveFocus())
    await userEvent.tab()
    // Enter on the button removes it: the browser drops focus to the body, the window takes it.
    await userEvent.keyboard('{Enter}')
    await waitFor(() => expect(dialog).toHaveFocus())
    await userEvent.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Последняя' })).toHaveFocus()
    dialog.focus()
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Первая' })).toHaveFocus()
  })

  test('a handler that refuses keeps the window open; the newest handler is the one called', async () => {
    function Blocking() {
      const [blocked, setBlocked] = useState(true)
      const [open, setOpen] = useState(true)
      const containerRef = useRef<HTMLDivElement>(null)
      const triggerRef = useRef<HTMLButtonElement>(null)
      const { onBackdropMouseDown } = useModalFocus({
        open,
        containerRef,
        returnFocusRef: triggerRef,
        onRequestClose: () => {
          if (!blocked) setOpen(false)
        },
      })
      return (
        <>
          <button ref={triggerRef} type="button" onClick={() => setBlocked(false)}>
            Разрешить
          </button>
          {open && (
            <div data-testid="backdrop" onMouseDown={onBackdropMouseDown}>
              <div ref={containerRef} role="dialog" aria-label="Окно">
                <input aria-label="Поле" />
              </div>
            </div>
          )}
        </>
      )
    }
    render(<Blocking />)
    const field = await screen.findByLabelText('Поле')
    await waitFor(() => expect(field).toHaveFocus())
    await userEvent.keyboard('{Escape}')
    fireEvent.mouseDown(screen.getByTestId('backdrop'))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    // Re-rendering with the new handler must neither restart the effect nor take focus away.
    screen.getByRole('button', { name: 'Разрешить' }).focus()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Разрешить' })).toHaveFocus()
    expect(document.body.style.overflow).toBe('hidden')
    fireEvent.mouseDown(screen.getByTestId('backdrop'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(document.body.style.overflow).toBe('')
  })

  test('focus goes back to the element that had it when the window opened', async () => {
    render(
      <>
        <Harness onRequestClose={vi.fn()}>
          <button type="button">Кнопка</button>
        </Harness>
        <button type="button">Другая</button>
      </>,
    )
    const other = screen.getByRole('button', { name: 'Другая' })
    const trigger = screen.getByRole('button', { name: 'Открыть' })
    other.focus()
    fireEvent.click(trigger)
    await userEvent.keyboard('{Escape}')
    expect(other).toHaveFocus()
  })

  test('focus goes back to the trigger when the opener is gone or was the page body', async () => {
    render(
      <Harness onRequestClose={vi.fn()} unmountTrigger>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Открыть' }))
    expect(screen.queryByRole('button', { name: 'Открыть' })).not.toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('button', { name: 'Открыть' })).toHaveFocus()
  })

  test('closing without any trigger to return to does not fail', async () => {
    const view = render(
      <Harness onRequestClose={vi.fn()} withTrigger={false}>
        <button type="button">Кнопка</button>
      </Harness>,
    )
    expect(() => view.unmount()).not.toThrow()
  })
})
