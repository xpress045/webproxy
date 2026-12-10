
    // WebSocket URL rewriting
    const NativeWebSocket = window.WebSocket;

    window.WebSocket = function (url, protocols) {
        const target = new URL(
            String(url),
            window.__PYPROXY_BASE__
        );

        if (
            target.protocol !== "ws:" &&
            target.protocol !== "wss:"
        ) {
            throw new DOMException(
                "Invalid WebSocket URL",
                "SyntaxError"
            );
        }

        const proxyURL = new URL("/ws", location.href);

        proxyURL.protocol =
            location.protocol === "https:" ? "wss:" : "ws:";

        proxyURL.searchParams.set("url", target.href);

        return protocols === undefined
            ? new NativeWebSocket(proxyURL.href)
            : new NativeWebSocket(proxyURL.href, protocols);
    };

    window.WebSocket.prototype = NativeWebSocket.prototype;

    Object.defineProperties(window.WebSocket, {
        CONNECTING: { value: 0 },
        OPEN: { value: 1 },
        CLOSING: { value: 2 },
        CLOSED: { value: 3 }
    });
