/**
 * DSH 0.2.3-alpha.2 客户端插件最小合规骨架（脱敏参考，对照本机 dsh-xingxi / game-learn 提炼）
 * 关键铁律：
 *   1. 无 JSX，纯 React.createElement
 *   2. 只能通过 window.__ModuleLoader__.load + factory(require) 引入 'react'，严禁相对路径 require/import 子文件
 *   3. 必须包 React ErrorBoundary 兜错，绝不能白屏拖垮整个 DSH 窗口
 */
window.__ModuleLoader__.load({
  id: '@local/example-client',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    class PanelErrorBoundary extends React.Component {
      constructor(props) {
        super(props)
        this.state = { error: null }
      }

      static getDerivedStateFromError(error) {
        return { error }
      }

      componentDidCatch(error, info) {
        try {
          console.error('[example-client]', error, info)
        } catch {}
      }

      render() {
        if (this.state.error) {
          return h(
            'div',
            { style: { padding: 20, color: '#fca5a5', fontSize: 13 } },
            `页面渲染异常：${this.state.error?.message || String(this.state.error)}`,
          )
        }
        return this.props.children
      }
    }

    function SidebarIcon() {
      return h(
        'svg',
        { width: 18, height: 18, viewBox: '0 0 18 18', fill: 'none', stroke: 'currentColor', strokeWidth: 1.5 },
        h('circle', { cx: 9, cy: 9, r: 6 }),
      )
    }

    function MainPage() {
      return h('div', { style: { padding: 20 } }, '示例第一图层界面')
    }

    const SafePage = (props) => h(PanelErrorBoundary, null, h(MainPage, props))

    return {
      name: 'example-client',
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('sidebar.panellist', () =>
          ctx.slots.register(
            { name: 'sidebar.panellist', id: 'example-client', order: 26, label: () => '示例面板' },
            SidebarIcon,
          ),
        )
        ctx.slots.inject('main', () => ctx.slots.register({ name: 'main', key: 'example-client' }, SafePage))
      },
    }
  },
})
