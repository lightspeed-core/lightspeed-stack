@cfg_authorized @Authorized
Feature: streaming_query interrupt functional tests

  Clients can stop an in-progress streaming query by posting the request_id
  from the SSE start event to POST /v1/streaming_query/interrupt.

  Background:
    Given The service is started locally
      And The system is in default state
      And I set the Authorization header to Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6Ikpva
      And REST API service prefix is /v1
      And the Lightspeed stack configuration directory is "tests/e2e/configuration"
      And The service uses the lightspeed-stack-authorized.yaml configuration
      And The service is restarted

  @skip-in-prow @flaky
  Scenario: Interrupt stops an in-progress streaming query and a second interrupt is not applied
    When I start an authorized streaming query without waiting for completion
    """
    {"query": "Write a detailed explanation of Kubernetes architecture. Use multiple paragraphs.", "model": "{MODEL}", "provider": "{PROVIDER}"}
    """
    And I wait until the streaming query has emitted the first token
    And I interrupt the active streaming query with authorization
    Then The status code of the response is 200
      And the body of the response has the following structure
      """
      {
        "interrupted": true,
        "message": "Streaming request interrupted"
      }
      """
    When I interrupt the active streaming query with authorization
    Then The status code of the response is 200
      And the body of the response has the following structure
      """
      {
        "interrupted": false,
        "message": "Streaming request already completed; nothing to interrupt"
      }
      """
    When I wait until the streaming query finishes
    Then The streamed response ended with an interrupted event and no end or error events
      And The streamed partial response is non-empty before the user stop indicator

  Scenario: User cannot interrupt another user's streaming query
    When I start an authorized streaming query without waiting for completion
    """
    {"query": "Explain container orchestration in detail across several paragraphs.", "model": "{MODEL}", "provider": "{PROVIDER}"}
    """
    And I wait until the streaming query has emitted the first token
    And I interrupt the active streaming query with authorization as a different user
    Then The status code of the response is 403
      And The body of the response contains does not own streaming request
    When I interrupt the active streaming query with authorization
    Then The status code of the response is 200
      And the body of the response has the following structure
      """
      {
        "interrupted": true,
        "message": "Streaming request interrupted"
      }
      """
    When I wait until the streaming query finishes
    Then The streamed response ended with an interrupted event and no end or error events
