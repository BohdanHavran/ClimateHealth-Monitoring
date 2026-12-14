output "host" {
  description = "DNS address of the database instance."
  value       = aws_db_instance.this.address
}

output "master_secret_arn" {
  description = "Secrets Manager secret that RDS manages for the master user; JSON keys username and password."
  value       = aws_db_instance.this.master_user_secret[0].secret_arn
}
