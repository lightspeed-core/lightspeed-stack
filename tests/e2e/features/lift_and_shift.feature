@cfg_lift_and_shift
Feature: Lift-and-shift configuration without inference.providers

  A configuration migrated the way the 0.7 guide said, with the OGX inference
  providers in the profile or native_override and no inference.providers, is
  served through providers derived at start (LCORE-6184).


  Background:
    Given The service is started locally
      And The system is in default state
      And I set the Authorization header to Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6Ikpva
      And REST API service prefix is /v1
      And the Lightspeed stack configuration directory is "tests/e2e/configuration"
      And The service uses the lightspeed-stack-lift-and-shift.yaml configuration
      And The service is restarted


  Scenario: The derived provider is registered and lists the default model
    Given The system is in default state
     When I access REST API endpoint "models" using HTTP GET method
     Then The status code of the response is 200
      And The body of the response contains {MODEL}

  @openai-only
  Scenario: A query is answered through the derived provider
    Given The system is in default state
     When I use "query" to ask question with authorization header
     """
     {"query": "Reply with the single word pong.", "model": "{MODEL}", "provider": "{PROVIDER}"}
     """
     Then The status code of the response is 200
