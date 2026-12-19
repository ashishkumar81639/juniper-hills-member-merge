FROM curlimages/curl:8.11.1
# Needs API_URL and API_KEY. Exits with an error if the pull could not be started.
CMD ["sh", "-c", "exec curl --fail --silent --show-error --retry 5 --retry-connrefused -o /dev/null -X POST -H \"Authorization: Bearer $API_KEY\" \"$API_URL/v1/ingest/runs\""]
