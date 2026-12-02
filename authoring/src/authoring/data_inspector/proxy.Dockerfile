# query_data's way out: a proxy that only connects to the hosts in $HOSTS (the catalog's data
# hosts, set by sandbox.py). Built by sandbox.py on first use.
FROM alpine:3.20
RUN apk add --no-cache tinyproxy \
    && printf 'Port 8888\nListen 0.0.0.0\nTimeout 600\nMaxClients 200\nFilter "/tmp/filter"\nFilterType ere\nFilterDefaultDeny Yes\nConnectPort 443\nLogLevel Notice\n' \
       > /etc/tinyproxy/tinyproxy.conf
USER nobody
CMD ["sh", "-c", "echo \"$HOSTS\" | tr ' ' '\\n' > /tmp/filter && exec tinyproxy -d -c /etc/tinyproxy/tinyproxy.conf"]
