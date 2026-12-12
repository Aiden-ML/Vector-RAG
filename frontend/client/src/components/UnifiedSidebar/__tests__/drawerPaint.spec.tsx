import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation, useNavigate } from 'react-router-dom';
import type { ReactNode } from 'react';
import usePlatformNavigation from '~/hooks/Nav/usePlatformNavigation';
import {
  COLLAPSED_WIDTH,
  DRAWER_UNPAINTED,
  EXPANDED_MIN,
  LABELED_WIDTH,
  MOBILE_DRAWER_ID,
} from '../constants';
import UnifiedSidebar from '../UnifiedSidebar';

/**
 * A closed drawer is translated off the viewport, which hides it without taking
 * it out of the paint: iOS Safari composites the scroller inside it separately
 * and can leave that layer behind at the position it held while open, so the
 * Projects and Pinned rows keep painting over the conversation. These pin the
 * one state that cannot happen — a settled, closed drawer still being painted —
 * and the two windows where painting it is exactly the point.
 *
 * React owns the resting value here; the slide's release in useDrawerSwipe hands
 * this same value back rather than clearing the property, because React will not
 * re-assert a prop whose value it has not changed. Both sides read one constant
 * so they cannot drift apart.
 */

const mockSidebarState = { isSmallScreen: true, expanded: false, setExpanded: jest.fn() };
const mockDesktopSidebar = jest.fn();

jest.mock('@librechat/client', () => ({
  useMediaQuery: () => false,
  useRemScale: () => 1,
  pxToRem: (value: number) => `${value / 16}rem`,
}));

jest.mock('~/hooks/Nav/useSidebarState', () => ({
  __esModule: true,
  default: () => mockSidebarState,
}));

jest.mock('~/hooks/Nav/useSidebarToggle', () => ({
  __esModule: true,
  default: () => ({ setSidebarOpen: jest.fn(), toggleSidebar: jest.fn() }),
}));

jest.mock('~/hooks/Nav/useUnifiedSidebarLinks', () => ({
  __esModule: true,
  default: () => [],
}));

jest.mock('~/hooks', () => ({
  useLocalize: () => (key: string) => key,
  useShowMarketplace: () => false,
}));

jest.mock('@librechat/chat/react', () => ({
  ...jest.requireActual('@librechat/chat/react'),
  ChatProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

jest.mock('~/Providers', () => ({
  ChatFormProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  ActivePanelProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
}));

jest.mock('~/components/SidePanel/Nav', () => ({
  __esModule: true,
  default: () => <div data-testid="side-panel-nav" />,
}));

jest.mock('~/components/Nav/AutomationsNavButton', () => ({
  __esModule: true,
  default: () => null,
}));

jest.mock('../mobile', () => ({
  MobileHeader: () => <div data-testid="mobile-header" />,
  MobileBottomBar: () => <div data-testid="mobile-bottom-bar" />,
  MobileShortcutTargets: () => <div data-testid="mobile-shortcut-targets" />,
}));

jest.mock('../Sidebar', () => ({
  __esModule: true,
  default: (props: object) => {
    mockDesktopSidebar(props);
    return <div data-testid="desktop-sidebar" />;
  },
}));

const drawerVisibility = (expanded: boolean, isSliding: boolean): string => {
  mockSidebarState.expanded = expanded;
  const { unmount } = render(
    <MemoryRouter>
      <UnifiedSidebar isSliding={isSliding} switchToHistory={true} />
    </MemoryRouter>,
  );
  const drawer = document.getElementById(MOBILE_DRAWER_ID);
  if (drawer == null) {
    throw new Error('the mobile drawer did not render');
  }
  const { visibility } = drawer.style;
  unmount();
  return visibility;
};

describe('mobile drawer painting', () => {
  beforeEach(() => {
    mockSidebarState.isSmallScreen = true;
  });
  it('is not painted once closed and settled', () => {
    expect(drawerVisibility(false, false)).toBe(DRAWER_UNPAINTED);
  });

  /** Recoil's flip is deferred past the opening frames and the closing
   *  transition outlives it at the other end, so the committed state brackets
   *  the wrong window; `isSliding` is what covers the travel. */
  it('is painted while a slide is still travelling', () => {
    expect(drawerVisibility(false, true)).toBe('');
  });

  it('is painted while open', () => {
    expect(drawerVisibility(true, false)).toBe('');
  });
});

describe('desktop navigation labels sizing', () => {
  beforeEach(() => {
    localStorage.clear();
    mockSidebarState.isSmallScreen = false;
    mockSidebarState.expanded = true;
    mockDesktopSidebar.mockClear();
  });

  afterEach(() => {
    mockSidebarState.isSmallScreen = true;
  });

  it('adds label space without overwriting the stored panel width', () => {
    localStorage.setItem('side:width', '380');
    const sidebar = (showLabels: boolean) => (
      <MemoryRouter>
        <UnifiedSidebar switchToHistory showLabels={showLabels} />
      </MemoryRouter>
    );
    const { container, rerender } = render(sidebar(false));
    const aside = container.querySelector('aside');
    expect(aside).toHaveStyle({ width: '23.75rem' });
    rerender(sidebar(true));
    expect(aside).toHaveStyle({ width: '34.5rem' });
    expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
      expect.objectContaining({
        width: 552,
        minWidth: EXPANDED_MIN + LABELED_WIDTH - COLLAPSED_WIDTH,
        showLabels: true,
      }),
    );
    expect(localStorage.getItem('side:width')).toBe('380');
    rerender(sidebar(false));
    expect(aside).toHaveStyle({ width: '23.75rem' });
  });

  it('keeps labels available when the content panel is collapsed', () => {
    mockSidebarState.expanded = false;
    const { container } = render(
      <MemoryRouter>
        <UnifiedSidebar switchToHistory showLabels />
      </MemoryRouter>,
    );
    expect(container.querySelector('aside')).toHaveStyle({ width: '14rem' });
    expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
      expect.objectContaining({
        width: 224,
        minWidth: 224,
        maxWidth: 224,
      }),
    );
  });

  function PlatformControls() {
    const location = useLocation();
    const navigate = useNavigate();
    const { openPlatform } = usePlatformNavigation();
    const actions: [string, () => void][] = [
      ['Automations', () => openPlatform('/automations')],
      ['Assets', () => openPlatform('/assets')],
      ['Evals', () => openPlatform('/evals')],
      ['New chat', () => navigate('/chat', { state: { hideSidebarForNewChat: true } })],
      ['Back', () => navigate(-1)],
    ];

    return (
      <>
        <output>{location.pathname + location.search + location.hash}</output>
        {actions.map(([label, action]) => (
          <button key={label} onClick={action}>
            {label}
          </button>
        ))}
      </>
    );
  }

  it.each([true, false])(
    'restores an expanded=%s panel after leaving a platform page',
    (expanded) => {
      mockSidebarState.expanded = expanded;
      const source = '/chat/example?projectId=example#message';
      render(
        <MemoryRouter initialEntries={[source]}>
          <UnifiedSidebar switchToHistory />
          <PlatformControls />
        </MemoryRouter>,
      );

      for (const [label, path] of [
        ['Automations', '/automations'],
        ['Assets', '/assets'],
        ['Evals', '/evals'],
      ]) {
        fireEvent.click(screen.getByRole('button', { name: label }));
        expect(screen.getByRole('status')).toHaveTextContent(path);
        expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
          expect.objectContaining({ expanded: false }),
        );
      }

      fireEvent.click(screen.getByRole('button', { name: 'Evals' }));
      expect(screen.getByRole('status')).toHaveTextContent(source);
      expect(mockDesktopSidebar).toHaveBeenLastCalledWith(expect.objectContaining({ expanded }));

      fireEvent.click(screen.getByRole('button', { name: 'Assets' }));
      fireEvent.click(screen.getByRole('button', { name: 'Back' }));
      expect(screen.getByRole('status')).toHaveTextContent(source);
      expect(mockDesktopSidebar).toHaveBeenLastCalledWith(expect.objectContaining({ expanded }));
    },
  );

  it('returns to chat when closing a directly opened platform entry', () => {
    render(
      <MemoryRouter initialEntries={['/evals']}>
        <UnifiedSidebar switchToHistory />
        <PlatformControls />
      </MemoryRouter>,
    );
    expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
      expect.objectContaining({ expanded: false }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Evals' }));
    expect(screen.getByRole('status')).toHaveTextContent('/chat');
  });

  it('opens and closes a feature page panel without changing the chat preference', () => {
    mockSidebarState.expanded = false;
    render(
      <MemoryRouter initialEntries={['/chat']}>
        <UnifiedSidebar switchToHistory />
        <PlatformControls />
      </MemoryRouter>,
    );
    const desktopProps = () => mockDesktopSidebar.mock.lastCall?.[0];
    fireEvent.click(screen.getByRole('button', { name: 'Evals' }));
    expect(desktopProps()?.expanded).toBe(false);
    act(() => desktopProps()?.onExpand());
    expect(desktopProps()?.expanded).toBe(true);
    expect(screen.getByRole('status')).toHaveTextContent('/evals');
    act(() => desktopProps()?.onCollapse());
    expect(desktopProps()?.expanded).toBe(false);
    expect(screen.getByRole('status')).toHaveTextContent('/evals');
    act(() => desktopProps()?.onExpand());
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(desktopProps()?.expanded).toBe(false);
    expect(screen.getByRole('status')).toHaveTextContent('/chat');
  });

  it('temporarily collapses for a new chat started from the rail', () => {
    const source = '/chat/example';
    render(
      <MemoryRouter initialEntries={[source]}>
        <UnifiedSidebar switchToHistory />
        <PlatformControls />
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
    expect(screen.getByRole('status')).toHaveTextContent('/chat');
    expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
      expect.objectContaining({ expanded: false }),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('status')).toHaveTextContent(source);
    expect(mockDesktopSidebar).toHaveBeenLastCalledWith(
      expect.objectContaining({ expanded: true }),
    );
  });

  it('does not change the mobile drawer when labels are enabled', () => {
    mockSidebarState.isSmallScreen = true;
    const { container } = render(
      <MemoryRouter>
        <UnifiedSidebar switchToHistory showLabels />
      </MemoryRouter>,
    );
    expect(container.querySelector('aside')).toBeNull();
    expect(document.getElementById(MOBILE_DRAWER_ID)).toBeInTheDocument();
    expect(mockDesktopSidebar).not.toHaveBeenCalled();
  });
});
