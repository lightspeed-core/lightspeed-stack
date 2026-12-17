# List of scenarios

Run order matches [`test_list.txt`](../../tests/e2e/test_list.txt).

## [`authorized_noop.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/authorized_noop.feature)

* Check if the authorized endpoint works fine when user_id and auth header are not provided
* Check if the authorized endpoint works when auth token is not provided
* Check if the authorized endpoint works when user_id is not provided
* Check if the authorized endpoint rejects empty user_id
* Check if the authorized endpoint works when providing proper user_id

## [`health.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/health.feature)

* Check if service report proper readiness state
* Check if service report proper liveness state

## [`info.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/info.feature)

* Check if the OpenAPI endpoint works as expected
* Check if info endpoint is working
* Check if tools endpoint is working
* Check if metrics endpoint is working

## [`models.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/models.feature)

* Check if models endpoint is working
* Check if models can be filtered
* Check if filtering rejects unknown model type

## [`rest_api.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/rest_api.feature)

* Check if the OpenAPI endpoint works as expected

## [`shields.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/shields.feature)

* Shields endpoint returns every configured shield type
* Shields endpoint returns an empty list when no shields are configured

## [`shields_question_validity.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/shields_question_validity.feature)

* question_validity allows in-topic and rejects off-topic questions
* question_validity allows in-topic and rejects off-topic questions via streaming_query

## [`shields_redaction.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/shields_redaction.feature)

* redaction shield redacts matching PII and leaves non-matching text unchanged
* redaction shield redacts matching PII and leaves non-matching text unchanged via streaming_query

## [`shields_overrides.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/shields_overrides.feature)

* shield_ids overrides change which shields apply to the request
* shield_ids validation failures return the expected error response

## [`shields_granite_guardian.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/shields_granite_guardian.feature)

CI uses `mock-guardian`. Real model: [Granite Guardian: mock vs real](e2e_testing.md#granite-guardian-mock-ci-vs-real-model-local).

* granite_guardian allows a legitimate in-topic question
* granite_guardian blocks jailbreak risk at input
* granite_guardian blocks unsafe generated output
* granite_guardian blocks poisoned MCP tool content at tool

## [`smoketests.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/smoketests.feature)

* Check if the main endpoint is reachable

## [`inline_rag.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/inline_rag.feature)

* Check if inline RAG source is registered
* Query with inline RAG returns relevant content
* Inline RAG query includes referenced documents
* Streaming query with inline RAG returns relevant content
* Responses API with inline RAG returns relevant content
* Streaming Responses API with inline RAG returns relevant content

## [`authorized_noop_token.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/authorized_noop_token.feature)

* Check if the authorized endpoint works when user_id is not provided
* Check if the authorized endpoint rejects empty user_id
* Check if the authorized endpoint works when providing proper user_id

## [`faiss.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/faiss.feature)

* check if vector store is registered
* Query vector db using the file_search tool

## [`opentelemetry.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/opentelemetry.feature)

* Successful responses request processing is visible in delivered telemetry
* PII in span content is redacted in-process before telemetry export

## [`prompts.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/prompts.feature)

* Create prompt returns 200 with prompt_id and version 1
* List prompts includes a newly created prompt
* Get prompt by id returns latest version
* Update prompt increments version
* Get prompt by id with version query returns that version
* Delete prompt returns deleted then not found on second delete
* Get prompt with invalid prompt_id returns bad request
* Update prompt with invalid prompt_id returns bad request
* Delete prompt with invalid prompt_id returns bad request
* Get non-existent prompt returns not found
* Get prompt by id with unknown version returns not found
* Update non-existent prompt returns not found
* Create prompt with missing required field returns unprocessable entity
* Create prompt with empty prompt returns unprocessable entity
* Create prompt with unknown field returns unprocessable entity
* Get prompt with invalid version query returns unprocessable entity
* Update prompt with empty prompt returns unprocessable entity
* Update prompt with missing version returns unprocessable entity
* Update prompt with invalid version returns unprocessable entity
* Update prompt with unknown field returns unprocessable entity

## [`query.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/query.feature)

* Check if LLM responds properly to restrictive system prompt to sent question with different system prompt
* Check if LLM responds properly to non-restrictive system prompt to sent question with different system prompt
* Check if LLM ignores new system prompt in same conversation
* Check if LLM responds to sent question with error when attempting to access conversation
* Check if LLM responds to sent question with error when attempting to access conversation with incorrect conversation ID format
* Check if LLM responds for query request with error for missing query
* Check if LLM responds for query request with error for missing query
* Check if LLM responds for query request for missing model and provider
* Check if LLM responds for query request with error for missing model
* Check if LLM responds for query request with error for missing provider
* Check if LLM responds for query request with error for unknown model
* Check if LLM responds for query request with error for unknown provider
* Check if LLM responds properly when XML and JSON attachments are sent
* Check if LLM responds properly when a valid image attachment is sent
* Check if LLM responds properly when a valid WebP image attachment is sent
* Check if query rejects WebP-declared attachment with mismatched magic bytes
* Check if query rejects image attachment with mismatched attachment_type and content_type
* Check if query rejects image attachment with valid base64 but non-image data
* Check if query rejects image attachment with invalid base64 content
* Check if LLM responds properly when text and image attachments are sent together
* Check if query with shields returns 413 when question is too long for model context
* Check if query without shields returns 413 when question is too long for model context

## [`responses.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/responses.feature)

* Responses returns 200 for minimal request
* Responses accepts passthrough parameters with valid types
* Responses returns 422 for unknown JSON fields on the request body
* Responses returns 422 when input is a bare JSON array
* Responses accepts string input
* Responses accepts structured input as a list of message objects
* Responses omits model and auto-selects when only input is sent
* Responses returns 404 for unknown model segment in provider slash model id
* Responses returns 404 for unknown provider segment in provider slash model id
* Responses returns 422 when conversation and previous_response_id are both set
* Responses returns 422 for malformed conversation id
* Responses returns 422 when previous_response_id looks like a moderation id
* Responses returns 404 for unknown existing-format conversation id
* Responses continues a thread using previous_response_id from latest turn
* Responses continues a thread using conversation id
* Responses forks to a new conversation when previous_response_id is not the latest turn
* Responses endpoint with tool_choice none answers knowledge question without file search usage
* Check if responses endpoint with client-provided file_search and tool_choice auto answers a knowledge question
* Check if responses endpoint with client-provided file_search and tool_choice required invokes document search for a basic question
* Check if responses endpoint with client-provided file_search selected by tool_choice answers a knowledge question
* Check if responses endpoint with client-provided file_search allowed in automatic mode answers a knowledge question
* Check if responses endpoint with client-provided file_search allowed in required mode invokes document search for a basic question
* Allowed tools auto mode with only MCP in allowlist does not use file search for knowledge question
* Required allowed_tools with invalid filter returns no tool invocations on knowledge question

## [`responses_streaming.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/responses_streaming.feature)

* Streaming responses returns 200 for minimal request
* Streaming responses accepts passthrough parameters with valid types
* Streaming responses returns 422 for unknown JSON fields on the request body
* Streaming responses returns 422 for invalid include enum value
* Streaming responses returns 422 when metadata values are not strings
* Streaming responses returns 422 when parallel_tool_calls is not a boolean
* Streaming responses returns 422 when input is a bare JSON array
* Streaming responses accepts string input
* Streaming responses accepts structured input as a list of message objects
* Streaming responses omits model and auto-selects like query when only input is sent
* Streaming responses returns 404 for unknown model segment in provider slash model id
* Streaming responses returns 404 for unknown provider segment in provider slash model id
* Streaming responses returns 422 when conversation and previous_response_id are both set
* Streaming responses returns 422 for malformed conversation id
* Streaming responses returns 422 when previous_response_id looks like a moderation id
* Streaming responses returns 404 for unknown existing-format conversation id
* Streaming responses continues a thread using previous_response_id from latest turn
* Streaming responses continues a thread using conversation id
* Streaming responses forks to a new conversation when previous_response_id is not the latest turn

## [`a2a.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/a2a.feature)

* Discover the agent and complete one task
* Multi-turn conversation keeps context
* Streaming message produces a completed task
* Viewer views agent card but cannot send messages

## [`rlsapi_v1.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/rlsapi_v1.feature)

* Basic inference with minimal request (question only)
* Inference with full context (systeminfo populated)
* Empty/whitespace question returns 422
* Response contains valid structure (data.text, data.request_id)
* Multiple requests generate unique request_ids

## [`streaming_query.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/streaming_query.feature)

* Check if streaming_query response in tokens matches the full response
* Check if LLM responds properly to restrictive system prompt to sent question with different system prompt
* Check if LLM responds properly to non-restrictive system prompt to sent question with different system prompt
* Check if LLM ignores new system prompt in same conversation
* Check if LLM responds for streaming_query request with error for missing query
* Check if LLM responds for streaming_query request for missing model and provider
* Check if LLM responds for streaming_query request with error for missing model
* Check if LLM responds for streaming_query request with error for missing provider
* Check if LLM responds for streaming_query request with error for unknown model
* Check if LLM responds for streaming_query request with error for unknown provider
* Check if LLM responds properly when XML and JSON attachments are sent
* Check if LLM responds properly when a valid image attachment is sent via streaming
* Check if streaming_query rejects WebP-declared attachment with mismatched magic bytes
* Check if streaming_query rejects image attachment with mismatched attachment_type and content_type
* Check if streaming_query rejects image attachment with valid base64 but non-image data
* Check if streaming_query rejects image attachment with invalid base64 content
* Check if LLM responds properly when text and image attachments are sent together via streaming
* Check if streaming_query with shields returns 413 when question is too long for model context
* Check if streaming_query without shields returns 200 and error in stream when question is too long for model context

## [`vector_stores.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/vector_stores.feature)

* List vector stores returns 200
* Create vector store with empty body returns 422
* Create vector store with extra fields returns 422
* Update vector store with empty body returns 422
* Add file to vector store with empty body returns 422

## [`conversation_cache_v2.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/conversation_cache_v2.feature)

* V2 conversations endpoint WITHOUT no_tools (known bug - empty vector DB)
* V2 conversations endpoint finds the correct conversation when it exists
* V2 conversations/{conversation_id} endpoint finds conversation with full metadata
* V2 conversations/{conversation_id} GET endpoint fails when conversation_id is malformed
* V2 conversations/{conversation_id} GET endpoint fails when conversation does not exist
* V2 conversations DELETE endpoint removes the correct conversation
* V2 conversations/{conversation_id} DELETE endpoint fails when conversation_id is malformed
* V2 conversations DELETE endpoint fails when the conversation does not exist
* V2 conversations PUT endpoint successfully updates topic summary
* V2 conversations PUT endpoint fails when conversation_id is malformed
* V2 conversations PUT endpoint fails when conversation does not exist
* V2 conversations PUT endpoint fails with empty topic summary (422)
* Check conversations/{conversation_id} fails when cache not configured

## [`conversation-compaction.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/conversation-compaction.feature)

* the third query crosses the threshold, later summaries keep the earlier ones, recall and history survive
* the native stream announces compaction on the query that crosses the threshold
* compaction stays off when disabled, even past the threshold

## [`quota.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/quota.feature)

* responses reports the balances in its body, then is rejected
* streamed responses reports the balances in its terminal event, then is rejected
* infer is served once, then is rejected, when the quota subject is the user id
* the cluster balance is paid by every user and a rejected request costs nothing
* an exhausted balance is renewed by the scheduler while the service runs

## [`feedback.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/feedback.feature)

* Check if enabling the feedback is working
* Check if disabling the feedback is working
* Check if toggling the feedback with incorrect attribute name fails
* Check if getting feedback status returns true when feedback is enabled
* Check if getting feedback status returns false when feedback is disabled
* Check if feedback endpoint is not working when feedback is disabled
* Check if feedback endpoint fails when required fields are not specified
* Check if feedback endpoint is working when sentiment is negative
* Check if feedback endpoint is working when sentiment is positive
* Check if feedback submission fails when invalid sentiment is passed
* Check if feedback submission fails when nonexisting conversation ID is passed
* Check if feedback submission fails when conversation belongs to a different user
* Check if feedback endpoint fails when only empty string user_feedback is provided
* Check if sequential feedback status toggling maintains consistency
* Check if submitting duplicate feedback succeeds
* Check if feedback submittion fails when invalid feedback storage path is configured

## [`http_401_unauthorized.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/http_401_unauthorized.feature)

* Check if LLM responds to sent question with error when not authenticated
* Check if LLM responds to sent question with error when bearer token is missing
* Check if LLM responds to sent question with error when not authenticated (streaming_query)
* Check if conversations endpoint fails when the auth header is not present
* Check if conversations/{conversation_id} endpoint fails when the auth header is not present
* Check if rags endpoints responds with error when not authenticated
* Skills list returns 401 when not authenticated
* Prompts list returns 401 when not authenticated
* Prompts create returns 401 when not authenticated
* Prompts get by id returns 401 when not authenticated
* Prompts update returns 401 when not authenticated
* Prompts delete returns 401 when not authenticated
* Check if the authorized endpoint fails when user_id and auth header are not provided
* Check if the authorized endpoint works with proper user_id but bearer token is not present
* Check if the authorized endpoint works when auth token is malformed
* Request without authorization returns 401 (rlsapi infer)
* Request with empty bearer token returns 401 (rlsapi infer)
* Request without token returns 401 (RBAC)
* V2 conversations endpoint fails when auth header is not present
* V2 conversations/{conversation_id} endpoint fails when auth header is not present
* V2 conversations/{conversation_id} DELETE endpoint fails when auth header is not present
* V2 conversations PUT endpoint fails when auth header is not present
* Responses returns error when not authenticated
* Responses returns error when bearer token is missing
* Streaming responses returns error when not authenticated
* Streaming responses returns error when bearer token is missing
* Check if feedback endpoint is not working when not authorized
* Check if update feedback status endpoint is not working when not authorized
* Request fails when x-rh-identity header is missing (rh-identity)
* Request with malformed Authorization header returns 401 (RBAC)

## [`rbac.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/rbac.feature)

* Admin can access query endpoint
* Admin can access models endpoint
* Admin can list conversations
* User can access query endpoint
* User can list conversations
* Viewer can list conversations
* Viewer can access info endpoint
* Viewer cannot query - returns 403
* Query-only user can query without specifying model
* Query-only user cannot override model - returns 403
* Query-only user cannot list conversations - returns 403
* Query-only user cannot list skills - returns 403
* No-role user can access info endpoint (everyone role)
* No-role user cannot query - returns 403
* No-role user cannot list conversations - returns 403
* No-role user cannot hit responses API - returns 403
* Query on another user's conversation - returns 403
* Streaming query on another user's conversation - returns 403
* Accessing another user's responses returns 403 Forbidden - returns 403
* Accessing another user's streaming responses - returns 403

## [`rlsapi_v1_errors.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/rlsapi_v1_errors.feature)

* User without rlsapi_v1_infer permission returns 403
* User with rlsapi_v1_infer permission can access endpoint

## [`skills.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/skills.feature)

* Skill tools are registered when skills are configured
* LLM can discover skills via list_skills tool using query endpoint
* LLM can discover skills via list_skills tool using streaming_query endpoint
* LLM can Load a skill and use its instructions via query endpoint
* LLM can load a skill and use its instructions via streaming_query endpoint
* LLM can load a skill reference file via read_skill_resource tool using query endpoint
* LLM can load a skill reference file via read_skill_resource tool using streaming_query endpoint
* load_skill returns error for unknown skill name via query endpoint
* load_skill returns error for unknown skill name via streaming_query endpoint
* read_skill_resource returns error for nonexistent resource file via query endpoint
* read_skill_resource returns error for nonexistent resource file via streaming_query endpoint
* Duplicate skill activation in same conversation returns already-loaded note via query endpoint
* LLM completes list_skills then load_skill then read_skill_resource via query endpoint
* LLM completes list_skills then load_skill then read_skill_resource via streaming_query endpoint
* Skills directory path discovers all skills in subdirectories via query endpoint
* Skills directory path discovers all skills in subdirectories via streaming_query endpoint
* Skill tools are not registered when no skills are configured

## [`authorized_rh_identity.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/authorized_rh_identity.feature)

* Request fails when identity field is missing
* Request succeeds with valid User identity and required entitlements
* Request succeeds with valid System identity and required entitlements
* Request fails when required entitlement is missing
* Request fails when entitlement exists but is_entitled is false
* Request fails when User identity is missing user_id
* Request fails when User identity is missing username
* Request fails when System identity is missing cn

## [`mcp_servers_api.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/mcp_servers_api.feature)

* List MCP servers returns pre-configured servers
* List MCP servers response has expected structure
* Register duplicate MCP server returns 409
* Delete statically configured MCP server returns 403
* Delete non-existent MCP server returns 200 with not-found outcome
* Register MCP server with missing required fields returns 422
* Register MCP server with invalid URL scheme returns 422
* Register and delete MCP server lifecycle

## [`mcp.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/mcp.feature)

* Check if tools endpoint succeeds when MCP file-based auth token is passed
* Check if query endpoint succeeds when MCP file-based auth token is passed
* Check if streaming_query endpoint succeeds when MCP file-based auth token is passed
* Check if tools endpoint succeeds when MCP kubernetes auth token is passed
* Check if query endpoint succeeds when MCP kubernetes auth token is passed
* Check if streaming_query endpoint succeeds when MCP kubernetes auth token is passed
* Check if tools endpoint reports error when MCP kubernetes invalid auth token is passed
* Check if query endpoint reports error when MCP kubernetes invalid auth token is passed
* Check if streaming_query endpoint reports error when MCP kubernetes invalid auth token is passed
* Check if tools endpoint succeeds when MCP client-provided auth token is passed
* Check if query endpoint succeeds when MCP client-provided auth token is passed
* Check if streaming_query endpoint succeeds when MCP client-provided auth token is passed
* Check if tools endpoint succeeds by skipping when MCP client-provided auth token is omitted
* Check if query endpoint succeeds by skipping when MCP client-provided auth token is omitted
* Check if streaming_query endpoint succeeds by skipping when MCP client-provided auth token is omitted
* Check if tools endpoint reports error when MCP client-provided invalid auth token is passed
* Check if query endpoint reports error when MCP client-provided invalid auth token is passed
* Check if streaming_query endpoint reports error when MCP client-provided invalid auth token is passed
* Check if tools endpoint succeeds when MCP OAuth auth token is passed
* Check if query endpoint succeeds when MCP OAuth auth token is passed
* Check if streaming_query endpoint succeeds when MCP OAuth auth token is passed
* Check if tools endpoint reports error when MCP OAuth requires authentication
* Check if query endpoint reports error when MCP OAuth requires authentication
* Check if streaming_query endpoint reports error when MCP OAuth requires authentication
* Check if tools endpoint reports error when MCP OAuth invalid auth token is passed
* Check if query endpoint reports error when MCP OAuth invalid auth token is passed
* Check if streaming_query endpoint reports error when MCP OAuth invalid auth token is passed
* Check if MCP client auth options endpoint is working
* Check if tools endpoint lists tools of both MCP servers when two servers are configured
* Check if query endpoint succeeds when two MCP servers are configured
* Check if streaming_query endpoint succeeds when two MCP servers are configured
* Check if blocking responses endpoint succeeds when two MCP servers are configured
* Check if tools endpoint reports error when MCP file-based invalid auth token is passed
* Check if query endpoint reports error when MCP file-based invalid auth token is passed
* Check if streaming_query endpoint reports error when MCP file-based invalid auth token is passed

## [`mcp_servers_api_auth.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/mcp_servers_api_auth.feature)

* List MCP servers returns 401 without auth token
* Register MCP server returns 401 without auth token
* Delete MCP server returns 401 without auth token

## [`mcp_servers_api_no_config.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/mcp_servers_api_no_config.feature)

* List MCP servers returns empty list when none configured

## [`byok_pdf.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/byok_pdf.feature)

* PDF-built inline RAG source is registered
* Query retrieves content sourced from the PDF
* Streaming query retrieves content sourced from the PDF

## [`okp_rag.feature`](https://github.com/lightspeed-core/lightspeed-stack/blob/main/tests/e2e/features/okp_rag.feature)

Konflux only (`@konflux-only`) in CI. Local: [Running OKP RAG tests locally](e2e_testing.md#running-okp-rag-tests-locally).

* Offline mode query with inline RAG returns rag_chunks and referenced_documents
* Online mode streaming query with inline RAG returns referenced_documents
* Query with inline RAG with dynamic semantic filter returns rag_chunks and referenced_documents
* Offline query API with OKP tool RAG has rag_chunk and referenced_documents returned
* Query succeeds with empty rag_chunks when OKP server is unavailable
* Streaming query succeeds with empty referenced_documents when OKP server is unavailable
* Query returns no rag_chunks and no reference_documents when OKP is disabled
* Streaming query returns no referenced_documents when OKP is disabled
