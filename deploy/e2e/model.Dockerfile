# The scripted stand-in for a model, as a container. FOR THE END-TO-END TESTS ONLY.
# It is benchmarks/cloud/fake_model.py: a fixed script, NOT a model. Nothing an answer made
# with it says about a document means anything.
FROM python:3.13-slim
COPY benchmarks/cloud/fake_model.py /fake_model.py
USER 10003:10003
EXPOSE 8612
HEALTHCHECK --interval=5s --timeout=3s --start-period=3s --retries=5 \
  CMD ["python", "-c", "import socket; socket.create_connection(('127.0.0.1', 8612), 2).close()"]
# The second argument is the address to listen on: inside a container it has to be all
# of them, or the worker's container could not reach it.
CMD ["python", "/fake_model.py", "8612", "0.0.0.0"]
