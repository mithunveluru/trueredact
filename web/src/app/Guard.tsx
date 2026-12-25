import { Component, type ReactNode } from 'react'

/** A fault in one screen leads to the problem screen, never to an empty page. */
export class Guard extends Component<{
  onError: (error: unknown) => void
  children: ReactNode
}> {
  state = { broken: false }
  static getDerivedStateFromError() {
    return { broken: true }
  }
  componentDidCatch(error: unknown) {
    this.props.onError(error)
  }
  render() {
    return this.state.broken ? null : this.props.children
  }
}
