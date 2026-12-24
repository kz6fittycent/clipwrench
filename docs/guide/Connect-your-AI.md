# Connect your AI

Any app that can start a local MCP server (often called "stdio") should work. So far it was tested with the official MCP
Inspector and our own test client. If your app works, or doesn't, please
[tell us](https://github.com/kz6fittycent/clipwrench/issues).

## Claude Code

    claude mcp add clipwrench -- /snap/bin/clipwrench mcp

## Other apps

Many apps use a JSON file like this one. Look in your app's own documentation for where it goes.

```json
{
  "mcpServers": {
    "clipwrench": {
      "command": "/snap/bin/clipwrench",
      "args": ["mcp"]
    }
  }
}
```

## Apps that need a web address

    clipwrench serve

It prints an address and a token; give both to your app. Only this computer can connect. `--lan` with `--host` and this
computer's address lets others on your network in. That connection is not encrypted, so never put it on the internet.

AI chats that run only in a web browser can't reach your computer, so they don't work with ClipWrench.
