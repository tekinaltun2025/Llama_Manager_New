import { useEffect, useRef, useCallback } from 'react';

/**
 * Aynı origin üzerinden WebSocket açar, kopunca artan bekleme ile yeniden bağlanır.
 * Backend yeniden başladığında panelin "donuk" kalmasını engeller.
 */
export const useWebSocket = (url, onMessage) => {
  const ws = useRef(null);
  const retry = useRef(0);
  const timer = useRef(null);
  const closedByUs = useRef(false);
  const handler = useRef(onMessage);

  handler.current = onMessage;

  const connect = useCallback(() => {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}${url}`;
    const socket = new WebSocket(wsUrl);
    ws.current = socket;

    socket.onopen = () => {
      retry.current = 0;
    };

    socket.onmessage = (event) => {
      try {
        handler.current(JSON.parse(event.data));
      } catch {
        /* JSON olmayan çerçeve: yoksay */
      }
    };

    socket.onclose = () => {
      if (closedByUs.current) return;
      const delay = Math.min(15000, 1000 * 2 ** retry.current);
      retry.current += 1;
      timer.current = setTimeout(connect, delay);
    };

    socket.onerror = () => socket.close();
  }, [url]);

  useEffect(() => {
    closedByUs.current = false;
    connect();
    return () => {
      closedByUs.current = true;
      clearTimeout(timer.current);
      ws.current?.close();
    };
  }, [connect]);
};
