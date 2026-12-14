# Partial configuration: bucket, key and region come from env/<environment>_be.config at init time.
terraform {
  backend "s3" {}
}
