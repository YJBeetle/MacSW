#import <AppKit/AppKit.h>
#import <sys/wait.h>

int main(void)
{
    @autoreleasepool {
        NSApplication *app = [NSApplication sharedApplication];
        NSURL *runner = [[NSBundle mainBundle] URLForResource:@"run" withExtension:nil];
        if (!runner) return 2;
        NSTask *task = [NSTask new];
        task.executableURL = runner;
        task.arguments = @[@"solidworks"];
        NSPipe *output = [NSPipe pipe];
        task.standardOutput = output;
        task.standardError = output;
        NSError *error = nil;
        if ([task launchAndReturnError:&error]) {
            NSData *data = [[output fileHandleForReading] readDataToEndOfFile];
            [task waitUntilExit];
            if (task.terminationStatus == 0) return 0;
            error = [NSError errorWithDomain:@"MacSWWineARM64Lab"
                                        code:task.terminationStatus
                                    userInfo:@{NSLocalizedDescriptionKey:
                [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"请查看实验目录的 evidence/solidworks.log。"}];
        }
        [app activateIgnoringOtherApps:YES];
        NSAlert *alert = [NSAlert new];
        alert.messageText = @"SOLIDWORKS 实验启动失败";
        alert.informativeText = error.localizedDescription;
        [alert runModal];
        return 1;
    }
}
