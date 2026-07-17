"""Email service for sending notifications"""
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from aiosmtplib import SMTP, SMTPException

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)


class EmailService:
    """Service for sending emails"""
    
    @staticmethod
    async def send_email(
        to_email: str,
        subject: str,
        html_content: str,
        text_content: str
    ) -> None:
        """
        Send an email
        
        Args:
            to_email: Recipient email
            subject: Email subject
            html_content: HTML email body
            text_content: Plain text email body
            
        Raises:
            SMTPException: If email sending fails
        """
        if not settings.enable_email:
            logger.info(f"Email sending disabled; Subject: {subject}, To: {to_email}")
            return
        
        try:
            message = MIMEMultipart("alternative")
            message["Subject"] = subject
            message["From"] = settings.from_email
            message["To"] = to_email
            
            message.attach(MIMEText(html_content, "html"))
            message.attach(MIMEText(text_content, "plain"))
            
            async with SMTP(
                hostname=settings.smtp_server,
                port=settings.smtp_port,
                start_tls=True,
                use_tls=False
            ) as smtp:
                if settings.smtp_username and settings.smtp_password:
                    await smtp.login(settings.smtp_username, settings.smtp_password)
                await smtp.send_message(message)
            
            logger.info(f"Email sent successfully to {to_email}")
            
        except SMTPException as e:
            logger.error(f"Failed to send email to {to_email}: {e}")
            raise e
    
    @staticmethod
    async def send_registration_email(email: str, first_name: str) -> None:
        """Send welcome email to newly registered user"""
        subject = "Welcome to 180Medical!"
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <title>Welcome to 180Medical</title>
        </head>
        <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
                <h2>Welcome to 180Medical, {first_name}!</h2>
                <p>Thank you for registering with 180Medical. Your account has been created successfully.</p>
                <p>You can now log in and start uploading files securely.</p>
                <p style="margin: 20px 0;">
                    <a href="{settings.frontend_base_url}" style="background-color: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">
                        Login to Your Account
                    </a>
                </p>
                <p>If you have any questions, feel free to contact our support team.</p>
                <p>Best regards,<br>The 180Medical Team</p>
            </div>
        </body>
        </html>
        """
        
        text_content = f"""
        Welcome to 180Medical, {first_name}!
        
        Thank you for registering with 180Medical. Your account has been created successfully.
        
        You can now log in and start uploading files securely.
        
        Visit {settings.frontend_base_url} to login to your account.
        
        If you have any questions, feel free to contact our support team.
        
        Best regards,
        The 180Medical Team
        """
        
        await EmailService.send_email(email, subject, html_content, text_content)
    
    @staticmethod
    async def send_password_reset_email(email: str, reset_link: str) -> None:
        """Send password reset email"""
        if not settings.enable_email:
            logger.info(f"Email sending disabled; reset link: {reset_link}")
            return
        
        subject = "Password Reset Request"
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <title>Password Reset</title>
        </head>
        <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
                <h2>Password Reset Request</h2>
                <p>You requested a password reset for your account.</p>
                <p>Click the link below to reset your password:</p>
                <p style="margin: 20px 0;">
                    <a href="{reset_link}" style="background-color: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">
                        Reset Password
                    </a>
                </p>
                <p><strong>Reset Link:</strong> {reset_link}</p>
                <p>If you didn't request this reset, please ignore this email.</p>
                <p>This link will expire in 15 minutes.</p>
                <p>For security reasons, please reset your password as soon as possible.</p>
                <hr>
                <p style="font-size: 12px; color: #666;">
                    If the button doesn't work, copy and paste the link into your browser.
                </p>
            </div>
        </body>
        </html>
        """
        
        text_content = f"""
        Password Reset Request
        
        You requested a password reset for your account.
        
        Click this link to reset your password: {reset_link}
        
        If you didn't request this reset, please ignore this email.
        This link will expire in 15 minutes.
        """
        
        await EmailService.send_email(email, subject, html_content, text_content)
    @staticmethod
    async def send_sso_welcome_email(email: str, first_name: str, password: str) -> None:
        """Send welcome email to newly registered SSO user with their generated password"""
        subject = "Welcome to 180Medical - Your Account Credentials"
        
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <meta charset="utf-8">
            <title>Welcome to 180Medical</title>
        </head>
        <body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px;">
                <h2>Welcome to 180Medical, {first_name}!</h2>
                <p>An account has been created for you via SSO. Below are your temporary credentials for direct login if needed.</p>
                <div style="background-color: #f8f9fa; padding: 15px; border-radius: 5px; margin: 20px 0; border: 1px solid #dee2e6;">
                    <p style="margin: 0;"><strong>Email:</strong> {email}</p>
                    <p style="margin: 5px 0 0 0;"><strong>Password:</strong> <code style="background: #eee; padding: 2px 4px; border-radius: 3px;">{password}</code></p>
                </div>
                <p>You can use these credentials to log in directly at {settings.frontend_base_url}.</p>
                <p style="margin: 20px 0;">
                    <a href="{settings.frontend_base_url}" style="background-color: #007bff; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">
                        Login to Your Account
                    </a>
                </p>
                <p>For security reasons, we recommend you change your password after your first login.</p>
                <p>Best regards,<br>The 180Medical Team</p>
            </div>
        </body>
        </html>
        """
        
        text_content = f"""
        Welcome to 180Medical, {first_name}!
        
        An account has been created for you via SSO. Below are your temporary credentials for direct login if needed.
        
        Email: {email}
        Password: {password}
        
        Visit {settings.frontend_base_url} to login to your account.
        
        For security reasons, we recommend you change your password after your first login.
        
        Best regards,
        The 180Medical Team
        """
        
        await EmailService.send_email(email, subject, html_content, text_content)
