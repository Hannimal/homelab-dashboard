# Same Debian as the Pi, whose net-snmp still offers the DES privacy that older QNAPs use
FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends python3 snmp && rm -rf /var/lib/apt/lists/*
COPY agent.py qnap.py /app/
CMD ["python3", "-B", "/app/agent.py"]
