@echo off
rem Starts the Finance Hub MCP server on 127.0.0.1:8486 (see ..\mcp_server.py).
rem uv installs the one dependency (the MCP package) into its own cached environment.
"%USERPROFILE%\.local\bin\uv.exe" run --quiet --script "%~dp0..\mcp_server.py"
