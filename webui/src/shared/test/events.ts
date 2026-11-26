/** Deliver protocol events while leaving rendering and subscription cleanup real. */
export class TestStream extends EventTarget {
  static instances: TestStream[] = [];
  readyState = 1;
  closed = false;
  onerror: ((event: Event) => void) | null = null;
  onopen: (() => void) | null = null;
  constructor(readonly url: string) {
    super();
    TestStream.instances.push(this);
  }
  close() {
    this.closed = true;
  }
  emit(name: string, data: unknown) {
    this.dispatchEvent(new MessageEvent(name, { data: JSON.stringify(data) }));
  }
}
